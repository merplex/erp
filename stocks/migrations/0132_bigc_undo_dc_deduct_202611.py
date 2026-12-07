import datetime
import importlib

from django.db import migrations, transaction
from django.utils import timezone

# ผู้ใช้ขอ 2026-12-07: DC ใบ Big C ที่ส่งก่อน 01/10/2569 ถูกกดยืนยัน "หักรอบ พ.ย. 2569" ใน A5
# แต่เงินรอบ 02/11 (ก่อนขายแฟคตอริ่งจริงใน ต.ค.) ไม่ได้ลงในระบบ — ใบก่อน ต.ค. ติ๊ก Paid แบบสถานะอย่างเดียว (0131)
# รายการหักจึงไปเป็นเงินออกจากบัญชีหลักแยกทีละแถว (~387,053.86) ที่ไม่มีเงินเข้ามาคู่กัน
# -> ลบรายการหัก DC รอบ พ.ย. ของใบเหล่านั้น + ยอดปรับ DC รอบ พ.ย. (สมุดบัญชีลบตาม CASCADE)
#    DC ยังเป็นสีเขียว (is_dc_confirmed) = ติ๊กอย่างเดียว เหมือน Rebate รอบ Paid 2-11-26
# ไม่แตะ DC/Rebate รอบ ธ.ค. (ใบ ต.ค. หักจากยอด Aira ถูกที่แล้ว)
MONTH = datetime.date(2026, 11, 1)
CUTOFF = datetime.datetime(2026, 10, 1)


def undo(apps, schema_editor):
    SalesReceipt = apps.get_model('stocks', 'SalesReceipt')
    SalesPayment = apps.get_model('stocks', 'SalesPayment')
    SalesDeliveryLog = apps.get_model('stocks', 'SalesDeliveryLog')
    DeductionAdjustment = apps.get_model('stocks', 'DeductionAdjustment')

    ivs = [iv for iv, _, _ in importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031').IVS]
    customer_ids = set(SalesReceipt.objects.filter(receipt_number__in=ivs)
                       .values_list('sales_order__customer_id', flat=True)) - {None}
    if not customer_ids:
        return  # DB ใหม่ / ไม่มีข้อมูลชุดนี้

    rows = SalesPayment.objects.filter(
        order__customer_id__in=customer_ids, deduction_kind='DC', deduct_month=MONTH,
        deduction_log__shipped_date__lt=timezone.make_aware(CUTOFF))
    adjustments = DeductionAdjustment.objects.filter(customer_id__in=customer_ids, month=MONTH, kind='DC')
    with transaction.atomic():
        log_ids = list(rows.values_list('deduction_log_id', flat=True))
        order_ids = set(rows.values_list('order_id', flat=True))
        total = sum((p.amount for p in rows), 0)
        count = rows.count()
        rows.delete()  # สมุดบัญชี (BankTransaction.sales_payment) ลบตาม CASCADE
        adj = list(adjustments.values_list('amount', flat=True))
        adjustments.delete()
        SalesDeliveryLog.objects.filter(pk__in=log_ids).update(is_dc_confirmed=True)
    print(f"\n  Big C DC รอบ พ.ย. 2569: ลบรายการหัก {count} แถว (รวม {total:,.2f})"
          f"{' + ยอดปรับ ' + ', '.join(f'{a:,.2f}' for a in adj) if adj else ''} — DC ยังเป็นสีเขียว", end='')

    if order_ids:
        # สถานะรับเงินของ SO + รอบเดือน พ.ย. คำนวณใหม่ (เฉพาะเมื่อมีข้อมูลจริง — DB ใหม่ไม่ถึงตรงนี้)
        from stocks.models import SalesOrder, resync_factoring_month
        for order in SalesOrder.objects.filter(pk__in=order_ids):
            order.update_payment_status()
        for customer_id in customer_ids:
            resync_factoring_month(customer_id, MONTH)


class Migration(migrations.Migration):

    dependencies = [
        ('stocks', '0131_bigc_paid_before_202610'),
    ]

    operations = [
        migrations.RunPython(undo, migrations.RunPython.noop),
    ]
