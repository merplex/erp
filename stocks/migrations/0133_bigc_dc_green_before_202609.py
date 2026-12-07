import datetime
import importlib

from django.db import migrations, transaction
from django.utils import timezone

# ผู้ใช้ขอ 2026-12-07: DC ของใบ Big C ที่ส่งก่อน 01/09/2569 ที่ยังไม่เขียว -> เขียวทั้งหมด
# ติ๊กสถานะอย่างเดียว (update ตรง ๆ) ไม่สร้างรายการหัก DC — เงินรอบนั้นไม่ได้ลงในระบบ (ดู 0131/0132)
CUTOFF = datetime.datetime(2026, 9, 1)


def mark_dc(apps, schema_editor):
    SalesReceipt = apps.get_model('stocks', 'SalesReceipt')
    SalesDeliveryLog = apps.get_model('stocks', 'SalesDeliveryLog')

    ivs = [iv for iv, _, _ in importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031').IVS]
    customer_ids = set(SalesReceipt.objects.filter(receipt_number__in=ivs)
                       .values_list('sales_order__customer_id', flat=True)) - {None}
    if not customer_ids:
        return  # DB ใหม่ / ไม่มีข้อมูลชุดนี้
    with transaction.atomic():
        count = SalesDeliveryLog.objects.filter(
            sales_order__customer_id__in=customer_ids, credit_note_item__isnull=True,
            shipped_date__lt=timezone.make_aware(CUTOFF), is_dc_confirmed=False).update(is_dc_confirmed=True)
    print(f"\n  Big C ส่งก่อน 01/09/2569 -> DC เขียว {count} แถว", end='')


class Migration(migrations.Migration):

    dependencies = [
        ('stocks', '0132_bigc_undo_dc_deduct_202611'),
    ]

    operations = [
        migrations.RunPython(mark_dc, migrations.RunPython.noop),
    ]
