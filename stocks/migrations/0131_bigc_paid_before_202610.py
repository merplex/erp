import datetime
import importlib

from django.db import migrations, transaction
from django.utils import timezone

# ผู้ใช้ขอ 2026-12-07: ใบ IV ของ Big C ที่ส่งก่อน 1 ต.ค. 2569 ทั้งหมด = รับเงินแล้ว (Paid)
# ขายแฟคตอริ่งไปหมดและเงินเข้าครบแล้ว -> เปลี่ยนสถานะอย่างเดียว ไม่สร้างรายการรับเงิน/ไม่แตะยอดเงิน
# สถานะ IV = PAID เมื่อรายการส่งของทุกแถวของวันส่งนั้นติ๊ก is_revenue_confirmed (receipt_payment_states)
# -> update ตรง ๆ (ไม่ผ่าน save_model ของ A5 ที่สร้างยอดรับเงิน / ไม่ผ่าน save() ที่คำนวณสต็อก/IV ใหม่)
# ลูกค้า Big C = ลูกค้าของใบ IV ในไฟล์ Rebate ที่ Big C แจ้ง (รายการเดียวกับ 0128) — ไม่เดาจากชื่อ
CUTOFF = datetime.datetime(2026, 10, 1)


def mark_paid(apps, schema_editor):
    SalesReceipt = apps.get_model('stocks', 'SalesReceipt')
    SalesDeliveryLog = apps.get_model('stocks', 'SalesDeliveryLog')
    Customer = apps.get_model('stocks', 'Customer')

    ivs = [iv for iv, _, _ in importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031').IVS]
    customer_ids = set(SalesReceipt.objects.filter(receipt_number__in=ivs)
                       .values_list('sales_order__customer_id', flat=True)) - {None}
    if not customer_ids:
        return  # DB ใหม่ / ไม่มีข้อมูลชุดนี้

    rows = SalesDeliveryLog.objects.filter(
        sales_order__customer_id__in=customer_ids, credit_note_item__isnull=True,
        shipped_date__lt=timezone.make_aware(CUTOFF), is_revenue_confirmed=False)
    with transaction.atomic():
        orders = set(rows.values_list('sales_order_id', flat=True))
        count = rows.update(is_revenue_confirmed=True)
    names = ', '.join(Customer.objects.filter(pk__in=customer_ids).values_list('company_name', flat=True))
    print(f"\n  Big C ({names}) ส่งก่อน 01/10/2569 -> Paid {count} แถว ({len(orders)} ใบสั่งขาย)", end='')


class Migration(migrations.Migration):

    dependencies = [
        ('stocks', '0130_deduction_adjustment'),
    ]

    operations = [
        migrations.RunPython(mark_paid, migrations.RunPython.noop),
    ]
