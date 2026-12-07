from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.db.models import Sum
from django.db.models.signals import post_delete, post_save
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.dispatch import receiver
import random # ✅ เพิ่มไว้บนสุดของไฟล์
import datetime
import re
import threading


def round_money(value):
    """ปัดยอดเงินเป็น 2 ตำแหน่ง (ยอดที่คิด VAT อาจมีทศนิยมเกิน แต่ช่องเงินใน DB เก็บได้แค่ 2 ตำแหน่ง)"""
    return Decimal(str(value or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class DocumentLock(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=50) # รองรับทั้ง ID ตัวเลขและเลขที่เอกสาร
    content_object = GenericForeignKey('content_type', 'object_id')
    locked_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('content_type', 'object_id')

    def is_expired(self):
        # ตั้งไว้ 10 นาที ถ้าเปิดทิ้งไว้เฉยๆ ไม่ทำอะไร 10 นาที ระบบจะปล่อยให้คนอื่นแย่งล็อกได้
        return (timezone.now() - self.locked_at).total_seconds() > 600 

    def __str__(self):
        return f"{self.user.username} ล็อก {self.content_type.model} ID:{self.object_id}"

def get_random_color():
    # สุ่มรหัสสี Hex เช่น #a1b2c3
    return "#{:06x}".format(random.randint(0, 0xFFFFFF))

# --- ฟังก์ชันช่วยรันเลขที่เอกสาร ---
def generate_number(prefix, model_class, field_name, ref_date=None):
    # ref_date = วันที่ของเอกสาร (เช่นวันที่ส่งของ/วันเปิดใบ) -> เดือนในเลขที่ตามวันที่เอกสาร
    # ไม่ส่งมา = ใช้วันนี้ (แบบเดิม) — ลำดับเลขรันต่อท้ายเลขล่าสุดของเดือนนั้นเสมอ
    ref_date = _as_date(ref_date) if ref_date else datetime.date.today()
    date_str = ref_date.strftime('%Y%m')
    base = f"{prefix}-{date_str}-"
    last = model_class.objects.filter(**{f"{field_name}__icontains": base}).order_by(field_name).last()
    if last:
        last_no = getattr(last, field_name).split('-')[-1]
        new_no = int(last_no) + 1
    else:
        new_no = 1
    return f"{base}{new_no:04d}"


# วันหยุดที่เงินไม่ออก/ไม่เข้าบัญชี นอกจากเสาร์-อาทิตย์ (เดือน, วัน) — ผู้ใช้กำหนด 2026-10-07
FIXED_HOLIDAYS = {(12, 31), (1, 1)}


def is_business_day(date):
    return date.weekday() < 5 and (date.month, date.day) not in FIXED_HOLIDAYS


def next_business_day_on_or_after(date):
    """ตรงวันหยุด (เสาร์-อาทิตย์, 31 ธ.ค., 1 ม.ค.) เลื่อนเป็นวันทำการถัดไป เช่น 1 ม.ค. 2570 (ศุกร์) -> 4 ม.ค."""
    while not is_business_day(date):
        date += datetime.timedelta(days=1)
    return date


def _as_date(value):
    # รับได้ทั้ง date/datetime/สตริง 'YYYY-MM-DD'
    if isinstance(value, str):
        return datetime.date.fromisoformat(value[:10])
    return value


def number_month(number):
    # 'SO-202609-0123' -> '202609' (รูปแบบอื่น -> None)
    parts = (number or '').split('-')
    if len(parts) == 3 and len(parts[1]) == 6 and parts[1].isdigit():
        return parts[1]
    return None

# 1. กลุ่มสินค้า
class ProductCategory(models.Model):
    name = models.CharField(max_length=100, verbose_name="กลุ่มสินค้า")
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    def __str__(self): return self.name
    class Meta: verbose_name_plural = "W2. กลุ่มสินค้า"

class ProductTag(models.Model):
    name = models.CharField(max_length=50, unique=True, verbose_name="ชื่อแท็ก")
    color = models.CharField(max_length=7, default=get_random_color, verbose_name="สีแท็ก (Hex)")
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True, verbose_name="วันที่สร้าง")

    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name = "แท็กสินค้า"
        verbose_name_plural = "W5. แท็กสินค้า (Product Tag)"

# 2. ผู้จำหน่าย
class Supplier(models.Model):
    TYPE_CHOICES = [('Domestic', 'ในประเทศ'), ('International', 'ต่างประเทศ')]
    supplier_code = models.CharField(max_length=50, unique=True, null=True, blank=True, verbose_name="รหัสผู้ขาย")
    company_name = models.CharField(max_length=255, verbose_name="ชื่อบริษัท")
    contact_person = models.CharField(max_length=255, verbose_name="ชื่อคนติดต่อ")
    address = models.TextField(verbose_name="ที่อยู่")
    phone = models.CharField(max_length=50, verbose_name="เบอร์โทร")
    payment_term = models.IntegerField(default=30, verbose_name="Credit (วัน)")
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='Domestic')
    vat = models.DecimalField(max_digits=5, decimal_places=2, default=7.00)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)
    def save(self, *args, **kwargs):
        if self.type == 'International': self.vat = 0
        # ช่องรหัสผู้ขายไม่บังคับกรอก แต่ถ้ากรอกห้ามซ้ำ — '' กับ '' ชนกันได้ใน unique constraint
        # จึงต้องแปลงค่าว่างเป็น None เพื่อให้ปล่อยว่างได้หลายรายการ
        if not self.supplier_code:
            self.supplier_code = None
        super().save(*args, **kwargs)
    def __str__(self): return self.company_name
    class Meta: verbose_name_plural = "P1. ผู้จำหน่าย (Supplier)"

# 3. ลูกค้า
class Customer(models.Model):
    buyer_code = models.CharField(max_length=50, unique=True, null=True, blank=True, verbose_name="รหัสผู้ซื้อ")
    company_name = models.CharField(max_length=255, verbose_name="ชื่อบริษัท")
    contact_person = models.CharField(max_length=255, verbose_name="ชื่อคนติดต่อ")
    address = models.TextField(verbose_name="ที่อยู่")
    phone = models.CharField(max_length=50, verbose_name="เบอร์โทร")
    tax_id = models.CharField(max_length=20, blank=True, verbose_name="เลขประจำตัวผู้เสียภาษี")
    # ใช้ในรายงานภาษีขาย (คอลัมน์ "สำนักงานใหญ่/สาขา")
    branch = models.CharField(max_length=100, blank=True, default='สำนักงานใหญ่', verbose_name="สำนักงานใหญ่/สาขา")
    payment_term = models.IntegerField(default=30, verbose_name="Credit (วัน)")
    vat = models.DecimalField(max_digits=5, decimal_places=2, default=7.00)
    notes = models.TextField(blank=True, null=True, verbose_name="หมายเหตุ")
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True) # แก้ไขจาก auto_True เป็น auto_now
    def save(self, *args, **kwargs):
        # ช่องรหัสผู้ซื้อไม่บังคับกรอก แต่ถ้ากรอกห้ามซ้ำ — '' กับ '' ชนกันได้ใน unique constraint
        # จึงต้องแปลงค่าว่างเป็น None เพื่อให้ปล่อยว่างได้หลายรายการ
        if not self.buyer_code:
            self.buyer_code = None
        super().save(*args, **kwargs)
    def __str__(self): return self.company_name
    BILLING_CYCLE_CHOICES = [
        ('MONTHLY', '1 เดือน (วันที่ 1 - สิ้นเดือน)'),
        ('HALF_MONTH', 'ครึ่งเดือน (1-15 / 16-สิ้นเดือน)'),
        ('TWO_MONTHS', '2 เดือน (ม.ค.-ก.พ. / มี.ค.-เม.ย. / ...)'),
        ('CUSTOM', 'ระบุช่วงวันที่เอง'),
    ]
    billing_cycle = models.CharField(
        max_length=20, choices=BILLING_CYCLE_CHOICES, default='MONTHLY', verbose_name="รอบวางบิล",
        help_text="ยอดส่งของในรอบเดียวกันนับเครดิตจากวันสิ้นรอบ")
    billing_ranges = models.CharField(
        max_length=100, blank=True, verbose_name="ช่วงวันที่ (ระบุเอง)",
        help_text="ใช้กับรอบ \"ระบุช่วงวันที่เอง\" — เช่น 1-10,11-20,21-31 (31 = วันสุดท้ายของเดือนนั้นเสมอ)")
    # วันกำหนดชำระ: สิ้นรอบ + เครดิต แล้วเลื่อนไปวันที่นี้ถัดไป
    # (เช่น เครดิต 75 วัน ชำระวันที่ 5: รอบ 1-15 มิ.ย. → 29 ส.ค. → 5 ก.ย.)
    payment_day = models.IntegerField(
        default=25,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        verbose_name="วันกำหนดชำระเงิน",
        help_text="ระบุวันที่ 1-31 (เกินวันสิ้นเดือน = สิ้นเดือน) — รอบครึ่งเดือน: ใช้กับรอบ 1-15"
    )
    payment_day_2 = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(31)],
        verbose_name="วันกำหนดชำระเงิน รอบ 16-สิ้นเดือน",
        help_text="ใช้กับรอบครึ่งเดือน เช่น รอบ 1-15 จ่ายวันที่ 18 / รอบ 16-สิ้นเดือน จ่ายวันที่ 3 (ว่าง = ใช้วันเดียวกับรอบ 1-15)")
    shift_weekend_to_monday = models.BooleanField(
        default=True, verbose_name="ครบกำหนดตรงวันหยุด เลื่อนเป็นวันทำการถัดไป",
        help_text="วันหยุด = เสาร์-อาทิตย์, 31 ธ.ค., 1 ม.ค. (เช่น ครบ 1 ม.ค. 2570 วันศุกร์ -> 4 ม.ค.)")

    @staticmethod
    def parse_billing_ranges(text):
        """'1-10,11-20,21-31' -> [10, 20, 31] (วันสิ้นแต่ละรอบ) — ต้องเริ่มที่ 1 ต่อกันไม่มีช่องว่าง และจบที่ 31"""
        ends, expected_start = [], 1
        for part in (text or '').replace(' ', '').split(','):
            if not part:
                continue
            m = re.fullmatch(r'(\d{1,2})-(\d{1,2})', part)
            if not m:
                raise ValidationError(f'รูปแบบ "{part}" ไม่ถูกต้อง ต้องเป็น เริ่ม-สิ้นสุด เช่น 1-15')
            start, end = int(m.group(1)), int(m.group(2))
            if start != expected_start:
                raise ValidationError(f'ช่วง "{part}" ต้องเริ่มที่วันที่ {expected_start}')
            if not start <= end <= 31:
                raise ValidationError(f'ช่วง "{part}" ไม่ถูกต้อง (วันที่ 1-31 และวันเริ่มต้องไม่เกินวันสิ้นสุด)')
            ends.append(end)
            expected_start = end + 1
        if not ends:
            raise ValidationError('กรุณาระบุช่วงวันที่ เช่น 1-15,16-31')
        if ends[-1] != 31:
            raise ValidationError('ช่วงสุดท้ายต้องจบที่ 31 (= วันสุดท้ายของเดือน)')
        return ends

    def clean(self):
        super().clean()
        if self.billing_cycle == 'CUSTOM':
            try:
                self.parse_billing_ranges(self.billing_ranges)
            except ValidationError as e:
                raise ValidationError({'billing_ranges': e.messages})

    def billing_period_end(self, ref_date):
        """วันสิ้นรอบวางบิลของยอดที่ส่งวันที่ ref_date"""
        import calendar
        last_day = lambda d: calendar.monthrange(d.year, d.month)[1]
        cycle = self.billing_cycle
        if cycle == 'HALF_MONTH':
            ends = [15, 31]
        elif cycle == 'TWO_MONTHS':
            # รอบละ 2 เดือนปฏิทิน จบที่สิ้นเดือนคู่ (ก.พ., เม.ย., ...)
            end_month = ref_date.replace(day=1) if ref_date.month % 2 == 0 else add_months(ref_date, 1, 1)
            return end_month.replace(day=last_day(end_month))
        elif cycle == 'CUSTOM':
            try:
                ends = self.parse_billing_ranges(self.billing_ranges)
            except ValidationError:
                ends = [31]
        else:  # MONTHLY
            ends = [31]
        for end in ends:
            d = ref_date.replace(day=min(end, last_day(ref_date)))
            if ref_date <= d:
                return d
        nxt = add_months(ref_date, 1, 1)
        return nxt.replace(day=min(ends[0], last_day(nxt)))

    def compute_payment_due_date(self, ref_date):
        """วันกำหนดรับเงิน = สิ้นรอบวางบิล + เครดิต -> เลื่อนไป "วันกำหนดชำระเงิน" ถัดไป
        -> ตรงเสาร์/อาทิตย์เลื่อนเป็นวันจันทร์ (ถ้าเปิด)

        เครดิตนับเป็นเดือนตามปฏิทิน ไม่นับวันเป๊ะๆ: 30 วัน = 1 เดือน, 15 วัน = ครึ่งเดือน
        เช่น สิ้นรอบ 15 มิ.ย. + 75 วัน (2.5 เดือน) -> 15 ส.ค. -> 31 ส.ค. (ไม่ใช่ 29 ส.ค.)"""
        import calendar
        last_day = lambda d: calendar.monthrange(d.year, d.month)[1]
        due = self.billing_period_end(ref_date)
        pay_day = self.payment_day
        if self.billing_cycle == 'HALF_MONTH' and due.day > 15 and self.payment_day_2:
            pay_day = self.payment_day_2  # รอบ 16-สิ้นเดือน มีวันจ่ายของตัวเอง
        months, days = divmod(self.payment_term or 0, 30)
        if months:
            # สิ้นเดือนเลื่อนไปสิ้นเดือน (28 ก.พ. + 1 เดือน = 31 มี.ค.)
            target = add_months(due, months, 1)
            due = target.replace(day=last_day(target) if due.day == last_day(due) else min(due.day, last_day(target)))
        if days == 15:
            if due.day == last_day(due):
                due = add_months(due, 1, 15)
            elif due.day == 15:
                due = due.replace(day=last_day(due))
            else:
                due += datetime.timedelta(days=15)
        elif days:
            due += datetime.timedelta(days=days)
        if pay_day:
            pay = add_months(due, 0, pay_day)
            if pay < due:
                pay = add_months(due, 1, pay_day)
            due = pay
        if self.shift_weekend_to_monday:
            due = next_business_day_on_or_after(due)
        return due
    # บัญชีที่ลูกค้าโอนเงินเข้าปกติ — เป็นบัญชีแฟคตอริ่งได้: เงินทุกใบเข้าแฟคตอริ่งก่อน แล้วโอนต่อเข้าบัญชีที่ผูก
    # (ใบที่ไม่ได้ขายแฟคตอริ่ง = ผ่าน 100% ไม่หัก ไม่มีดอกเบี้ย / ใบที่ขาย = เบิกล่วงหน้า+ส่วนที่เหลือตาม % ของบัญชี)
    receiving_account = models.ForeignKey(
        'BankAccount', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        limit_choices_to={'is_active': True}, verbose_name="บัญชีรับโอน",
        help_text="บัญชีที่ลูกค้าโอนเงินเข้า (รับเงินจาก A1/A2 และรายการรับเงินที่ไม่ได้เลือกบัญชีจะเข้าบัญชีนี้) "
                  "— ถ้าเป็นบัญชีแฟคตอริ่ง ยอดทั้งหมดเข้าแฟคตอริ่งก่อนแล้วโอนต่อเข้าบัญชีที่ผูกไว้ และใช้กับ action \"ขายแฟคตอริ่ง\"")
    # ใบสั่งขาย: ช่องบาร์โค้ด/สินค้าแสดงเฉพาะที่มีราคาสัญญากับลูกค้านี้ (ProductBarcodeAdmin/ProductAdmin.get_search_results
    # + js/sales_order_customer_filter.js) — รายการที่ไม่ใช่สินค้า (ค่าบริการ) เลือกได้เสมอ
    sell_contract_only = models.BooleanField(
        default=True, verbose_name="จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น",
        help_text="ติ๊ก = ตอนเปิดใบสั่งขาย ช่องเลือกสินค้าแสดงเฉพาะรายการที่มีราคาสัญญากับลูกค้านี้ (ด้านล่าง)")
    class Meta: verbose_name_plural = "S1. ลูกค้า (Customer)"

# 4. รายการสินค้า
class Product(models.Model):
    name = models.CharField(max_length=255, verbose_name="ชื่อสินค้า")
    category = models.ForeignKey(ProductCategory, on_delete=models.SET_NULL, null=True, blank=True)
    # ✅ เพิ่มฟิลด์แยกประเภท (True = สินค้ามีสต็อก, False = บริการ/ค่าใช้จ่าย)
    is_product = models.BooleanField(default=True, verbose_name="เป็นสินค้ามีสต๊อก")
    tags = models.ManyToManyField(ProductTag, blank=True, related_name='products', verbose_name="แท็ก")
    suppliers = models.ManyToManyField(Supplier, through='ProductSupplier', related_name='products')
    has_bom = models.BooleanField(default=False, verbose_name="มีBOM")
    # ต้นทุนเก็บทศนิยม 4 ตำแหน่ง (ราคาขายยัง 2 ตำแหน่ง)
    buy_price = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name="ราคาทุน (ใช้จริง)")
    auto_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0, blank=True, verbose_name="ต้นทุนอัตโนมัติ (Supplier+15%)")
    manual_buy_price = models.DecimalField(max_digits=14, decimal_places=4, default=0, blank=True, verbose_name="ต้นทุน (กำหนดเอง)")
    COST_SOURCE_CHOICES = [
        ('manual', 'กำหนดเอง'),
        ('bom', 'BOM'),
        ('supplier', 'Supplier +15%'),
    ]
    cost_source = models.CharField(max_length=10, choices=COST_SOURCE_CHOICES, default='supplier', blank=True, verbose_name="ที่มาต้นทุน")
    sale_price = models.DecimalField(max_digits=10, decimal_places=2, blank=True, verbose_name="ราคาขาย")
    unit = models.CharField(max_length=50, default="ชิ้น", verbose_name="หน่วย")
    stock_quantity = models.IntegerField(default=0, verbose_name="สต็อกปัจจุบัน")
    min_stock = models.PositiveIntegerField(default=0, verbose_name="สต็อกขั้นต่ำ (Min Stock)")
    production_lead_time = models.IntegerField(default=0, blank=True, null=True, verbose_name="ระยะเวลาผลิต (วัน)")
    delivery_lead_time = models.IntegerField(default=0, verbose_name="ระยะเวลาส่งมอบ (วัน)")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="prod_created")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="prod_updated")
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def save(self, *args, **kwargs):
        # manual_buy_price/auto_cost ไม่ได้ตั้ง null=True ที่ DB — ถ้าฟอร์มส่งช่องว่างมา
        # (ผู้ใช้ลบตัวเลขออกจนหมด ไม่ได้พิมพ์ 0) Django จะได้ None แล้วเซฟลง DB ไม่ได้
        # (NOT NULL constraint → error 500) จึงต้องกันไว้ตรงนี้ ให้ถือว่าว่าง = 0 เสมอ
        if self.manual_buy_price is None:
            self.manual_buy_price = Decimal('0')
        if self.auto_cost is None:
            self.auto_cost = Decimal('0')
        if not self.sale_price: self.sale_price = round_money(self.buy_price)
        super().save(*args, **kwargs)
    def __str__(self): return self.name

    @property
    def production_cost_avg(self):
        if not self.has_bom:
            return 0.0
        try:
            boms = self.bom_formulas.all()
            if boms.exists():
                total_sum = sum(float(bom.total_cost) for bom in boms)
                # ส่งค่าเป็นตัวเลข float ธรรมดา ห้ามมี html
                return float(total_sum / boms.count()) 
        except:
            return 0.0
        return 0.0
        # เติมตัวนี้เข้าไปครับ แอดมินถึงจะเห็นว่ามี BOM กี่ใบ
    def _bom_unit_cost(self):
        """ต้นทุน BOM แบบ Decimal เฉลี่ยจากทุกสูตรของสินค้านี้ (ใช้เทียบกับ Supplier+15% ใน recalc_cost_and_price)"""
        if not self.has_bom:
            return Decimal('0')
        try:
            # ข้ามสูตรที่มีตัวสินค้านี้เองเป็นวัตถุดิบ (เช่น สูตรแพ็ค 12 = สินค้าเดียวกัน 12 ชิ้น หรือวนผ่านสูตรวัตถุดิบ)
            # เพราะต้นทุนสูตรคิดจาก buy_price ของตัวเอง -> คำนวณใหม่ทุกครั้งจะคูณเพิ่มไปเรื่อยๆ
            boms = [bom for bom in self.bom_formulas.all() if not self._bom_uses_self(bom)]
            if not boms:
                return Decimal('0')
            total_sum = sum((bom.total_cost for bom in boms), Decimal('0'))
            return (Decimal(total_sum) / len(boms)).quantize(Decimal('0.0001'))
        except Exception:
            return Decimal('0')

    def _bom_uses_self(self, bom):
        """สูตรนี้ใช้สินค้านี้เองเป็นวัตถุดิบ ทั้งตรงๆ หรือผ่านสูตรของวัตถุดิบ (ไล่ทุกชั้น)"""
        seen = set()
        stack = [bom]
        while stack:
            current = stack.pop()
            if current.pk in seen:
                continue
            seen.add(current.pk)
            for ing in current.ingredients.select_related('material'):
                if ing.material_id == self.pk:
                    return True
                if ing.material.has_bom:
                    stack.extend(ing.material.bom_formulas.all())
        return False

    @property
    def bom_count(self):
        if not self.has_bom:
            return 0
        try:
            # ใช้ related_name ตัวเดียวกับที่คำนวณราคานั่นแหละ
            return self.bom_formulas.count()
        except:
            return 0

    @property
    def latest_barcode(self):
        # ดึงบาร์โค้ดตัวล่าสุด (ลำดับสุดท้ายที่เพิ่มเข้าไป)
        # ใช้ list() แทน .last() เพื่อให้ใช้ prefetch cache ได้ (ไม่งั้น .last() จะ clone queryset ใหม่แล้วยิง query ซ้ำ)
        barcodes = list(self.barcodes.all())
        return barcodes[-1].code if barcodes else "-"

    def recalc_cost_and_price(self):
        """
        คำนวณ auto_cost (supplier ราคาสูงสุด +15%), buy_price ที่ใช้จริง และ sale_price ใหม่ แล้วบันทึกถ้ามีค่าเปลี่ยน
        ลำดับการเลือก buy_price:
          1) manual_buy_price ถ้ามีค่า (>0) → ใช้ค่านี้เสมอ (cost_source='manual')
          2) ไม่งั้นเทียบ ต้นทุน BOM เฉลี่ย (ถ้ามีสูตร) กับ auto_cost (Supplier ราคาสูงสุด +15%) แล้วใช้ค่าที่ "สูงกว่า"
             (cost_source='bom' หรือ 'supplier' ตามค่าที่ถูกเลือก)
        sale_price = max(buy_price*1.15, contract ต่ำสุด)
        คืนค่า dict {field: new_value} เฉพาะฟิลด์ที่เปลี่ยน (ว่างถ้าไม่เปลี่ยน)
        """
        if not self.pk:
            return {}

        # เทียบราคาเป็นบาท (ราคา x เรทของแต่ละ supplier) — ราคา RMB/USD ต้องแปลงก่อนเทียบ
        best_supplier = self.product_suppliers.filter(
            latest_buy_price__gt=0
        ).annotate(
            _price_thb=models.ExpressionWrapper(models.F('latest_buy_price') * models.F('exchange_rate'),
                                                output_field=models.DecimalField())
        ).order_by('-_price_thb').first()
        new_auto_cost = (
            (best_supplier.price_thb * Decimal('1.15')).quantize(Decimal('0.0001'))
            if best_supplier else Decimal('0')
        )

        bom_cost = self._bom_unit_cost()

        manual = self.manual_buy_price or Decimal('0')
        if manual > 0:
            new_buy = manual
            new_source = 'manual'
        elif bom_cost > new_auto_cost:
            new_buy = bom_cost
            new_source = 'bom'
        else:
            new_buy = new_auto_cost
            new_source = 'supplier'

        new_sale = self.sale_price
        # เคยคิดราคาจาก BOM แต่ตอนนี้ไม่มีต้นทุนเลย (เช่น สูตรเดียวที่มีคือสูตรที่ใช้ตัวเองเป็นวัตถุดิบ ซึ่งถูกข้ามแล้ว)
        # -> ราคาขายเดิมคิดจากต้นทุน BOM ที่ใช้ไม่ได้ ต้องคิดใหม่ด้วย ไม่งั้นราคาขายที่เพี้ยนจะค้างอยู่
        if new_buy > 0 or self.cost_source == 'bom':
            min_sale = (new_buy * Decimal('1.15')).quantize(Decimal('0.01'))
            lowest_contract = CustomerProductContract.objects.filter(
                product=self, contract_price__gt=0
            ).order_by('contract_price').first()
            contract_price = lowest_contract.contract_price if lowest_contract else Decimal('0')
            new_sale = max(min_sale, contract_price)

        changes = {}
        if new_auto_cost != self.auto_cost:
            changes['auto_cost'] = new_auto_cost
        if new_buy != self.buy_price:
            changes['buy_price'] = new_buy
        if new_source != self.cost_source:
            changes['cost_source'] = new_source
        if new_sale != self.sale_price:
            changes['sale_price'] = new_sale

        if changes:
            Product.objects.filter(pk=self.pk).update(**changes)
            for field, value in changes.items():
                setattr(self, field, value)

        return changes

    class Meta: verbose_name_plural = "W1. รายการสินค้า (Product)"

class ProductBarcode(models.Model):
    product = models.ForeignKey(Product, related_name='barcodes', on_delete=models.CASCADE)
    code = models.CharField(max_length=100, unique=True, verbose_name="บาร์โค้ด")
    created_at = models.DateTimeField(auto_now_add=True)
    conversion_factor = models.DecimalField(
        max_digits=10, decimal_places=4, default=1,
        validators=[MinValueValidator(Decimal('0.0001'))],
        verbose_name="จำนวนต่อหน่วย",
        help_text="เช่น 1 ถุง = 1.5234 kg ให้ใส่ 1.5234",
    )
    unit_name = models.CharField(max_length=20, blank=True, null=True, verbose_name="ชื่อหน่วย")

    def get_forecast_stock(self):
        # 1. ดึงค่า "คาดการณ์ (Plan)" จากฟังก์ชัน get_available ใน Product
        # ถ้า Product ไม่มีฟังก์ชันนี้ หรือค่าเป็น None ให้เริ่มที่ 0
        if self.product and hasattr(self.product, 'get_available'):
            available_total = self.product.get_available() or 0
        else:
            # สำรองไว้เผื่อเรียกผ่าน field stock_quantity โดยตรง
            available_total = getattr(self.product, 'stock_quantity', 0) or 0
        
        factor = self.conversion_factor or 1
        
        # 2. คำนวณแบบปัดเศษทิ้ง (ขายได้กี่หน่วยเต็ม)
        # ใช้ max(0, ...) เพื่อไม่ให้โชว์สต็อกติดลบให้ลูกค้าตกใจ
        forecast_qty = max(0, available_total // factor)
        
        return f"{int(forecast_qty):,}"

    get_forecast_stock.short_description = "สต็อกคาดการณ์ (ตามหน่วย)"

    @property
    def unit_display(self):
        # ถ้าตัวคูณเป็น 1 หรือไม่ได้ใส่ชื่อหน่วย ให้ถือว่าเป็นหน่วยปกติ
        if self.conversion_factor <= 1 or not self.unit_name:
            return "หน่วยปกติ (ชิ้น)"
        return f"{self.unit_name} ({self.conversion_factor} ชิ้น)"
    
    def __str__(self):
        return self.code
    
    class Meta: verbose_name_plural = "W6. หน่วยขายตามบาร์โค้ด"

# 4.1 คลังสินค้า
class Warehouse(models.Model):
    TYPE_CHOICES = [('normal', 'ปกติ'), ('scrap', 'เศษเสีย')]
    name = models.CharField(max_length=100, unique=True, verbose_name="ชื่อคลัง")
    type = models.CharField(max_length=10, choices=TYPE_CHOICES, default='normal', verbose_name="ประเภทคลัง")
    is_default = models.BooleanField(
        default=False,
        verbose_name="คลังหลัก (ค่าเริ่มต้น)",
        help_text="สินค้าทุกรายการอยู่คลังนี้เป็นค่าเริ่มต้น (ใช้ค่า stock_quantity เดิมของสินค้าโดยตรง) มีได้คลังเดียวเท่านั้น",
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def save(self, *args, **kwargs):
        # คลังหลักมีได้แค่คลังเดียว — ถ้าตั้งคลังนี้เป็นหลัก ให้ปลดคลังอื่นออกอัตโนมัติ
        if self.is_default:
            Warehouse.objects.exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name_plural = "W3. คลังสินค้า (Warehouse)"

# 4.2 สต๊อกแยกคลัง (เฉพาะคลังที่ไม่ใช่คลังหลัก — คลังหลักใช้ Product.stock_quantity ตรงๆ
# เพื่อไม่ต้องแตะจุดคำนวณ/ตัดสต๊อกเดิมของระบบที่ผูกกับ stock_quantity อยู่จำนวนมาก)
class ProductStock(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='warehouse_stocks')
    warehouse = models.ForeignKey(Warehouse, on_delete=models.CASCADE, related_name='product_stocks')
    quantity = models.IntegerField(default=0, verbose_name="จำนวนคงเหลือ")

    class Meta:
        unique_together = ('product', 'warehouse')
        verbose_name_plural = "สต๊อกแยกคลัง"

    def __str__(self):
        return f"{self.product.name} @ {self.warehouse.name}: {self.quantity}"


def _warehouse_qty(product, warehouse):
    """อ่านจำนวนคงเหลือของสินค้าในคลังที่ระบุ (คลังหลักอ่านจาก Product.stock_quantity ตรงๆ)"""
    if warehouse.is_default:
        return product.stock_quantity or 0
    ps = ProductStock.objects.filter(product=product, warehouse=warehouse).first()
    return ps.quantity if ps else 0


def _warehouse_adjust(product, warehouse, delta):
    """ปรับจำนวนคงเหลือของสินค้าในคลังที่ระบุ (บวก/ลบตาม delta)"""
    if warehouse.is_default:
        Product.objects.filter(pk=product.pk).update(stock_quantity=models.F('stock_quantity') + delta)
    else:
        ps, _created = ProductStock.objects.get_or_create(product=product, warehouse=warehouse)
        ProductStock.objects.filter(pk=ps.pk).update(quantity=models.F('quantity') + delta)

# 4.3 โอนย้ายคลังสินค้า
class StockTransfer(models.Model):
    transfer_number = models.CharField(max_length=50, unique=True, editable=False, verbose_name="เลขที่เอกสาร")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")
    quantity = models.PositiveIntegerField(verbose_name="จำนวน")
    from_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name='transfers_out', verbose_name="คลังต้นทาง")
    to_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name='transfers_in', verbose_name="คลังปลายทาง")
    transfer_date = models.DateField(default=datetime.date.today, verbose_name="วันที่โอนย้าย")
    note = models.TextField(blank=True, verbose_name="หมายเหตุ")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="stock_transfers_created")
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def clean(self):
        if self.from_warehouse_id and self.to_warehouse_id and self.from_warehouse_id == self.to_warehouse_id:
            raise ValidationError("คลังต้นทางและคลังปลายทางต้องไม่ใช่คลังเดียวกัน")
        if self.pk is None and self.from_warehouse_id and self.product_id and self.quantity:
            available = _warehouse_qty(self.product, self.from_warehouse)
            if self.quantity > available:
                raise ValidationError(f"คลังต้นทาง \"{self.from_warehouse}\" มีสินค้าคงเหลือ {available} ไม่พอสำหรับโอน {self.quantity}")

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        if not self.transfer_number:
            self.transfer_number = generate_number('TR', StockTransfer, 'transfer_number')
        super().save(*args, **kwargs)
        if is_new:
            _warehouse_adjust(self.product, self.from_warehouse, -self.quantity)
            _warehouse_adjust(self.product, self.to_warehouse, self.quantity)

    def delete(self, *args, **kwargs):
        # คืนสต๊อกกลับตำแหน่งเดิมก่อนลบเอกสาร
        _warehouse_adjust(self.product, self.from_warehouse, self.quantity)
        _warehouse_adjust(self.product, self.to_warehouse, -self.quantity)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.transfer_number

    class Meta:
        verbose_name_plural = "W4. โอนย้ายคลังสินค้า (Stock Transfer)"

# --- สกุลเงินฝั่งซื้อ (ราคา Supplier / ใบสั่งซื้อ / การจ่ายเงิน) ---
# ExRate = บาทต่อ 1 หน่วยเงิน (เช่น RMB 5.2000) — บาท = 1 เสมอ
# ต้นทุนสินค้า (buy_price/auto_cost), รายงาน และสมุดบัญชี เป็นบาทเสมอ: แปลงด้วย ราคา x เรท
CURRENCY_CHOICES = [('THB', 'บาท'), ('RMB', 'RMB'), ('USD', 'USD')]
CURRENCY_LABELS = dict(CURRENCY_CHOICES)


def _exchange_rate_field(verbose_name="ExRate"):
    return models.DecimalField(max_digits=12, decimal_places=4, default=1,
                               validators=[MinValueValidator(Decimal('0.0001'))],
                               verbose_name=verbose_name, help_text="บาทต่อ 1 หน่วยเงิน (บาท = 1)")


def _normalize_rate(instance):
    """บาท -> เรท 1 เสมอ / สกุลอื่นต้องมีเรท > 0 (ว่าง = 1)"""
    if instance.currency == 'THB' or not instance.exchange_rate:
        instance.exchange_rate = Decimal('1')


def supplier_product_currencies(supplier_id, product_ids):
    """สกุลเงิน/เรท/ราคาที่ตั้งไว้ของสินค้าแต่ละตัวกับ supplier นี้ -> {product_id: ProductSupplier}
    (สินค้าที่ยังไม่ได้ตั้งราคากับ supplier นี้ไม่อยู่ในผลลัพธ์ = ไม่รู้สกุลเงิน)"""
    if not supplier_id or not product_ids:
        return {}
    return {ps.product_id: ps for ps in ProductSupplier.objects.filter(
        supplier_id=supplier_id, product_id__in=product_ids).select_related('product')}


def po_currency_warnings(po_currency, supplier_id, product_ids):
    """คำเตือนสกุลเงินของใบสั่งซื้อ: สินค้าในใบมีหลายสกุลเงิน / สกุลเงินของสินค้าไม่ตรงกับใบ"""
    by_currency = {}
    for ps in supplier_product_currencies(supplier_id, product_ids).values():
        by_currency.setdefault(ps.currency, []).append(ps.product.name)
    label = lambda code: CURRENCY_LABELS.get(code, code)
    if len(by_currency) > 1:
        detail = ' / '.join(f"{label(c)}: {', '.join(names)}" for c, names in sorted(by_currency.items()))
        return [f"สินค้าในใบนี้มีหลายสกุลเงิน ({detail}) — ใบสั่งซื้อ 1 ใบใช้ได้สกุลเดียว "
                f"ราคาสินค้าที่ต่างสกุลจะถูกแปลงด้วยเรทของใบ หรือแยกเป็นคนละใบ"]
    if by_currency:
        code = next(iter(by_currency))
        if code != po_currency:
            return [f"สินค้าในใบนี้ตั้งราคาเป็น {label(code)} แต่ใบสั่งซื้อเป็น {label(po_currency)}"]
    return []


class ProductSupplier(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='product_suppliers')
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, verbose_name="ผู้จำหน่าย")
    supplier_sku = models.CharField(max_length=100, blank=True, verbose_name="รหัสสินค้าฝั่ง Supplier")
    latest_buy_price = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name="ทุนล่าสุดจากเจ้านี้")
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='THB', verbose_name="สกุลเงิน")
    exchange_rate = _exchange_rate_field()
    class Meta: unique_together = ('product', 'supplier')

    @property
    def price_thb(self):
        """ราคาเป็นบาท (ราคา x เรท) — ใช้เทียบต้นทุนกับ supplier อื่น"""
        return (self.latest_buy_price or Decimal('0')) * (self.exchange_rate or Decimal('1'))

    def save(self, *args, **kwargs):
        _normalize_rate(self)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.supplier} - {self.product}"

    @property
    def price_display(self):
        """ราคาตามสกุลเงินที่ระบุ เช่น "12.50 RMB" (ทศนิยม 2-4 ตำแหน่ง ตัดศูนย์ท้ายเกิน 2 ตำแหน่ง)"""
        return f"{format_price_trim(self.latest_buy_price)} {CURRENCY_LABELS.get(self.currency, self.currency)}"


_COMPANY_WORDS = re.compile(
    r'ห้างหุ้นส่วนจำกัด|บริษัท|บจก\.?|หจก\.?|จำกัด|\(?มหาชน\)?|company\s+limited|co\.?,?\s*ltd\.?|limited|ltd\.?|inc\.?',
    re.IGNORECASE)


def supplier_short_name(name, limit=14):
    """ชื่อบริษัทแบบสั้น (ตัด บริษัท/จำกัด/Co., Ltd. แล้วตัดความยาว) — แสดงชื่อเต็มเป็น tooltip แทน"""
    short = ' '.join(_COMPANY_WORDS.sub(' ', name or '').split()).strip(' ,.') or (name or '')
    return short if len(short) <= limit else short[:limit - 1] + '…'


def format_price_trim(value):
    """12.5000 -> 12.50, 12.3450 -> 12.345, 1234 -> 1,234.00"""
    whole, dec = f"{value or 0:,.4f}".split('.')
    return f"{whole}.{dec.rstrip('0').ljust(2, '0')}"

@receiver(post_save, sender=ProductSupplier)
@receiver(post_delete, sender=ProductSupplier)
def recalc_product_cost_on_supplier_change(sender, instance, **kwargs):
    """เมื่อราคาผู้จำหน่าย (ProductSupplier) ถูกแก้ไข/ลบ ไม่ว่าจากหน้าไหน ให้คำนวณต้นทุนสินค้าที่เกี่ยวข้องใหม่"""
    instance.product.recalc_cost_and_price()

# 5. สูตรการผลิต (BOM)
class BOM(models.Model):
    # แก้ไขจาก OneToOneField เป็น ForeignKey และเปลี่ยน related_name เป็นพหูพจน์
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='bom_formulas')
    name = models.CharField(max_length=255, verbose_name="ชื่อสูตร")
    # สูตรเฉพาะลูกค้า: ชื่อสูตรเดียวกันมีได้หลายสูตรถ้าลูกค้าต่างกัน, ว่าง = ทุกลูกค้า (ดู pick_bom)
    customer = models.ForeignKey('Customer', on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='bom_formulas', verbose_name="ลูกค้า",
                                 help_text="ว่าง = ทุกลูกค้า (All) / ระบุ = ใช้สูตรนี้เฉพาะ SO ของลูกค้ารายนี้")
    unit = models.CharField(max_length=50, default="ชิ้น", verbose_name="หน่วยผลิต")
    production_time = models.IntegerField(default=1, verbose_name="เวลาผลิต (วัน)")
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="bom_creator")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="bom_editor")
    @property
    def total_cost(self): return sum(item.subtotal for item in self.ingredients.all())

    def __str__(self):
        try:
            # ดึงชื่อสินค้า และ ชื่อสูตร (บาร์โค้ด) มาโชว์
            p_name = self.product.name if self.product else "ไม่ระบุสินค้า"
            b_name = self.name if self.name else "ไม่มีชื่อสูตร"
            c_name = self.customer.company_name if self.customer_id else "ทุกลูกค้า"
            return f"{p_name} - {b_name} [{c_name}]"
        except Exception:
            return f"BOM ID: {self.id}" # ไม้ตายสุดท้ายถ้าพังจริงๆ ให้โชว์ ID แทน

    def clean(self):
        # ชื่อสูตรซ้ำได้เฉพาะเมื่อลูกค้าต่างกัน (ไม่ใส่เป็น DB constraint เพราะข้อมูลเดิมอาจมีชื่อซ้ำอยู่แล้ว)
        if self.name:
            dup = BOM.objects.filter(name=self.name, customer_id=self.customer_id).exclude(pk=self.pk)
            if dup.exists():
                who = self.customer.company_name if self.customer_id else "ทุกลูกค้า"
                raise ValidationError({'name': f"มีสูตรชื่อ \"{self.name}\" สำหรับ {who} อยู่แล้ว"})

    class Meta: verbose_name_plural = "O1. สูตรการผลิต (BOM)"


def pick_bom(product, barcode=None, customer=None):
    """เลือกสูตรผลิตให้รายการขาย/ใบสั่งผลิต
    สูตรที่ตรงบาร์โค้ด (ชื่อสูตร == รหัสบาร์โค้ด) ก่อน แล้วค่อยสูตรใดๆ ของสินค้า — ในแต่ละชั้น:
    สูตรเฉพาะลูกค้ารายนี้ > สูตรทุกลูกค้า (ไม่ระบุลูกค้า) ไม่ใช้สูตรที่ระบุเป็นของลูกค้ารายอื่นเด็ดขาด"""
    if not product:
        return None
    product_id = getattr(product, 'pk', product)
    customer_id = getattr(customer, 'pk', customer)
    base = BOM.objects.filter(product_id=product_id)
    tiers = []
    code = getattr(barcode, 'code', None)
    if code:
        tiers.append(base.filter(name=code))
    tiers.append(base)
    for qs in tiers:
        if customer_id:
            bom = qs.filter(customer_id=customer_id).order_by('-id').first()
            if bom:
                return bom
        bom = qs.filter(customer__isnull=True).order_by('-id').first()
        if bom:
            return bom
    return None

def production_barcode_choices(product_id):
    """บาร์โค้ดที่ใช้สั่งผลิตสินค้านี้ เรียงตามลำดับที่จะแสดง (ตัวแรก = ค่าที่เลือกให้อัตโนมัติ) — O2 ใบสั่งผลิต
    - "บาร์โค้ดมี BOM" = มีสูตรทุกลูกค้าที่ชื่อสูตร == รหัสบาร์โค้ด (กติกาเดียวกับ pick_bom)
    - มีบาร์ที่มี BOM: เอาเฉพาะบาร์ที่มี BOM, บาร์หลักขึ้นก่อนถ้ามี BOM, ที่เหลือบาร์ล่าสุดก่อน
    - ไม่มีบาร์ไหนมี BOM เลย (ใช้สูตรรวมของสินค้า): ทุกบาร์ บาร์หลักก่อน"""
    barcodes = list(ProductBarcode.objects.filter(product_id=product_id).order_by('id'))
    if not barcodes:
        return []
    codes = set(BOM.objects.filter(product_id=product_id, customer__isnull=True).values_list('name', flat=True))
    with_bom = [b for b in barcodes if b.code in codes]
    if not with_bom:
        return barcodes
    primary = barcodes[0]  # บาร์หลัก = บาร์โค้ดแรกที่เพิ่มให้สินค้า
    rest = sorted((b for b in with_bom if b.pk != primary.pk), key=lambda b: -b.pk)
    return ([primary] if primary in with_bom else []) + rest


def production_bom_for(product, barcode=None):
    """สูตรสำหรับใบสั่งผลิต (O2): มีบาร์โค้ด -> สูตรของบาร์นั้น (ชื่อสูตร == รหัสบาร์) ไม่มีก็ใช้ "สูตรรวม" ล่าสุดของสินค้า
    (สูตรที่ชื่อไม่ตรงบาร์ไหนของสินค้าเลย) — ไม่หยิบสูตรของบาร์อื่น เพราะขนาด/ปริมาณอาจคนละแบบ
    ไม่มีบาร์โค้ด = pick_bom แบบเดิม. ใบสั่งผลิตไม่ผูกลูกค้า -> เฉพาะสูตรทุกลูกค้า"""
    if not product:
        return None
    if barcode is None:
        return pick_bom(product)
    product_id = getattr(product, 'pk', product)
    base = BOM.objects.filter(product_id=product_id, customer__isnull=True)
    own = base.filter(name=barcode.code).order_by('-id').first()
    if own:
        return own
    codes = ProductBarcode.objects.filter(product_id=product_id).values_list('code', flat=True)
    return base.exclude(name__in=codes).order_by('-id').first()


class BOMIngredient(models.Model):
    bom = models.ForeignKey(BOM, on_delete=models.CASCADE, related_name='ingredients')
    material = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="วัตถุดิบ")
    barcode_obj = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ด/หน่วยวัตถุดิบ")
    quantity = models.DecimalField(max_digits=10, decimal_places=4, default=1.0000)
    is_scrap = models.BooleanField(
        default=False,
        verbose_name="เศษเสีย",
        help_text="ติ๊กถ้าวัตถุดิบตัวนี้ตอนผลิตจริง นอกจากตัดออกจากคลังหลักตามปกติแล้ว ให้ย้ายเข้าคลังเศษเสียด้วย",
    )

    def clean(self):
        if self.barcode_obj_id and self.material_id and self.barcode_obj.product_id != self.material_id:
            raise ValidationError({
                'barcode_obj': f"❌ บาร์โค้ด '{self.barcode_obj}' ไม่ใช่ของวัตถุดิบ '{self.material}' กรุณาเลือกใหม่"
            })

    @property
    def quantity_base(self):
        """จำนวนที่แปลงเป็นหน่วยหลักของวัตถุดิบแล้ว (ใช้ตัดสต็อกจริง)"""
        factor = self.barcode_obj.conversion_factor if self.barcode_obj else 1
        return self.quantity * factor

    @property
    def subtotal(self): return self.material.buy_price * self.quantity_base
    @property
    def get_unit(self):
        if self.barcode_obj:
            return self.barcode_obj.unit_display
        return self.material.unit if self.material else "-"

@receiver(post_save, sender=BOM)
@receiver(post_delete, sender=BOM)
def recalc_product_cost_on_bom_change(sender, instance, **kwargs):
    """เมื่อสูตร BOM ถูกเพิ่ม/แก้ไข/ลบ ให้คำนวณต้นทุนสินค้าที่ผูกกับสูตรนี้ใหม่ (เทียบ BOM cost กับ Supplier+15%)"""
    instance.product.recalc_cost_and_price()

@receiver(post_save, sender=BOMIngredient)
@receiver(post_delete, sender=BOMIngredient)
def recalc_product_cost_on_bom_ingredient_change(sender, instance, **kwargs):
    """เมื่อรายการวัตถุดิบในสูตร BOM ถูกแก้ไข/ลบ ให้คำนวณต้นทุนของสินค้าที่ใช้สูตรนี้ใหม่"""
    instance.bom.product.recalc_cost_and_price()

# 6. ระบบเอกสารสั่งซื้อ
class PurchaseOrder(models.Model):
    # ✅ 1. รวมญาติสถานะ (Legacy + New)
    # เพื่อให้ข้อมูลเก่าไม่หาย และรองรับระบบใหม่
    STATUS_CHOICES = [
        # --- กลุ่มเริ่มต้น ---
        ('Draft', '⚪ ร่าง (Draft)'),
        ('Pending', '⏳ รอรับของ/สั่งซื้อแล้ว (Pending)'), # (Legacy Default)
        ('Confirmed', '🔵 ยืนยัน (Confirmed)'),
        ('Ordered', '📝 สั่งซื้อแล้ว (Ordered)'),
        
        # --- กลุ่ม Tracking (B4 - ต่างประเทศ) ---
        ('Paid', '💰 จ่ายเงินแล้ว (Paid)'),
        ('Loaded', '📦 ขึ้นตู้แล้ว (Loaded)'),
        ('Departed', '🚢 ออกเดินทาง (Departed)'),
        ('Arrived', '🏁 ถึงไทย (Arrived)'),
        
        # --- กลุ่มรับของ (Warehouse) ---
        ('Received', '📥 รับของบางส่วน (Received)'), # (Legacy)
        ('Partially Received', '📥 รับของบางส่วน (Partial)'), # (New Standard)
        ('Completed', '✅ ปิดงาน/ครบถ้วน (Completed)'),
        
        # --- ยกเลิก ---
        ('Cancelled', '❌ ยกเลิก (Cancelled)'),
    ]

    # ✅ 2. สถานะการเงิน (แยกต่างหาก)
    PAYMENT_STATUS_CHOICES = [
        ('Unpaid', '🔴 ยังไม่จ่าย'),
        ('Partial', '🟠 จ่ายบางส่วน'),
        ('Paid', '🟢 จ่ายครบแล้ว'),
        ('SETTLED', '⚪ ปิดยอดกรณีพิเศษ'),
    ]

    # --- Fields ---
    po_number = models.CharField(max_length=50, unique=True, editable=False)
    supplier = models.ForeignKey('Supplier', on_delete=models.CASCADE)
    invoice_no_supplier = models.CharField(max_length=100, blank=True, verbose_name="เลข Invoice ผู้ขาย")
    # ใบสั่งซื้อ 1 ใบ = 1 สกุลเงิน + 1 เรท: ราคา/ยอดรวม/ยอดค้างจ่าย/ยอดจ่ายในใบเป็นสกุลนี้ (มูลค่าบาท = x เรท)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='THB', verbose_name="สกุลเงิน")
    exchange_rate = _exchange_rate_field()
    order_date = models.DateField(default=datetime.date.today, db_index=True)
    
    # ใช้ max_length=50 เพื่อรองรับทุก key
    status = models.CharField(max_length=50, default='Pending', choices=STATUS_CHOICES, verbose_name="สถานะเอกสาร")
    
    payment_status = models.CharField(max_length=20, default='Unpaid', choices=PAYMENT_STATUS_CHOICES, verbose_name="สถานะการเงิน")

    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    vat_percent = models.DecimalField(max_digits=5, decimal_places=2, default=7.00, verbose_name="VAT (%)")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    related_po = models.ForeignKey(
        'self', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        verbose_name="Related PO"
    )

    # --- Dates for Tracking ---
    paid_date = models.DateField(null=True, blank=True, verbose_name="วันที่จ่ายเงิน")
    loaded_date = models.DateField(null=True, blank=True, verbose_name="วันที่ขึ้นตู้")
    departed_date = models.DateField(null=True, blank=True, verbose_name="วันที่ออกเดินทาง")
    arrived_date = models.DateField(null=True, blank=True, verbose_name="วันที่ถึงไทย")
    received_date = models.DateField(null=True, blank=True, verbose_name="วันที่ถึงโกดัง (ล่าสุด)")
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="วันที่ยกเลิก")

    class Meta:
        verbose_name_plural = "P2. ใบสั่งซื้อ (Purchase)"

    def __str__(self):
        return f"{self.po_number} ({self.get_status_display()})"

    # ==========================================
    # 🧠 PROPERTIES
    # ==========================================
    @property
    def total_items_price(self):
        total = sum(item.quantity_ordered * item.unit_price for item in self.items.all())
        return Decimal(total)

    @property
    def vat_amount(self):
        return self.total_items_price * (self.vat_percent / Decimal(100))

    @property
    def grand_total(self):
        return self.total_items_price + self.vat_amount

    @property
    def total_paid_amount(self):
        return self.payment_logs.aggregate(t=Sum('amount'))['t'] or Decimal(0)

    @property
    def total_paid(self):
        return self.total_paid_amount

    @property
    def balance_due(self):
        return self.grand_total - self.total_paid_amount

    # ==========================================
    # 🚀 LOGIC: UPDATE STATUS
    # ==========================================
    def update_status(self):
        """เรียกเมื่อมีการเปลี่ยนแปลง Receipt Log"""
        total_ordered = self.items.aggregate(t=Sum('quantity_ordered'))['t'] or 0
        # ใช้ยอดสะสมระดับ PurchaseItem (เป็นชิ้นเสมอ) แทนการรวมดิบจาก receipt_logs
        # เพราะ receipt_logs.quantity_received อาจกรอกเป็นหน่วยบาร์โค้ด (เช่น แพ็ค) ไม่ใช่ชิ้น
        total_received = self.items.aggregate(t=Sum('quantity_received'))['t'] or 0

        if total_ordered > 0:
            if total_received >= total_ordered:
                self.status = 'Completed'
                if not self.received_date:
                    self.received_date = datetime.date.today()
            
            elif total_received > 0:
                self.status = 'Partially Received'
                if not self.received_date:
                    self.received_date = datetime.date.today()
            
            else:
                # Fallback: ถ้าลบของออกหมด ให้ถอยสถานะกลับตาม Timeline
                if self.arrived_date: self.status = 'Arrived'
                elif self.departed_date: self.status = 'Departed'
                elif self.loaded_date: self.status = 'Loaded'
                elif self.paid_date: self.status = 'Paid'
                else: self.status = 'Pending' # หรือ Confirmed ตามที่ใช้
                
                self.received_date = None

        self.save(update_fields=['status', 'received_date'])

    def update_payment_status(self):
        if self.payment_status == 'SETTLED':  # ปิดยอดกรณีพิเศษ = ตัดจบเอง ไม่คำนวณทับ
            return
        paid = self.total_paid_amount
        total = round_money(self.grand_total)
        if total > 0:
            if paid >= total: self.payment_status = 'Paid'
            elif paid > 0: self.payment_status = 'Partial'
            else: self.payment_status = 'Unpaid'
        self.save(update_fields=['payment_status'])

    # ==========================================
    # 💾 SAVE & DELETE (Safety First)
    # ==========================================
    def save(self, *args, **kwargs):
        # 1. รันเลข PO
        if not self.po_number:
            try:
                self.po_number = generate_number('PO', PurchaseOrder, 'po_number')
            except:
                pass 

        _normalize_rate(self)  # บาท = เรท 1

        # 2. Logic ต่างประเทศ (VAT 0)
        if self.supplier_id:
            if hasattr(self.supplier, 'type') and self.supplier.type == 'International':
                self.vat_percent = Decimal(0)

        # 3. บันทึกวันที่ยกเลิก (สำหรับหน้าประวัติสินค้า)
        if self.status == 'Cancelled':
            if not self.cancelled_at:
                self.cancelled_at = timezone.now()
        else:
            self.cancelled_at = None

        super().save(*args, **kwargs)

class PurchaseItem(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    barcode_obj = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ด/หน่วยสั่งซื้อ")
    quantity_unit = models.PositiveIntegerField(default=1, verbose_name="จำนวนที่สั่ง (ตามหน่วย)")
    quantity_ordered = models.PositiveIntegerField(verbose_name="จำนวนรวม (ชิ้น)")
    quantity_received = models.PositiveIntegerField(default=0, verbose_name="รับสะสม")
    # 4 ตำแหน่งให้ตรงกับต้นทุนสินค้า/ทุนจาก Supplier (0111_cost_4_decimals)
    unit_price = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name="ราคา/หน่วย")
    
    @property
    def total_paid(self):
        # ✅ ในเมื่อไม่มี related_name ต้องใช้ชื่อคลาสตัวเล็กตามด้วย _set
        # และเช็คว่าใน PurchasePaymentLog เปรมใช้ฟิลด์เงินชื่อ 'amount' หรือเปล่านะคะ
        if hasattr(self, 'purchasepaymentlog_set'):
            return sum(log.amount for log in self.purchasepaymentlog_set.all())
        return 0

    @property
    def total_price(self):
        # ✅ เช็คก่อนว่ามีค่าครบทั้งคู่ไหม ถ้าไม่มีให้คืนค่า 0 ไปก่อน
        if self.quantity_ordered is None or self.unit_price is None:
            return 0
        return self.quantity_ordered * self.unit_price

    def save(self, *args, **kwargs):
        # 🎯 ถ้าเลือกบาร์โค้ด: ดึงสินค้าจากบาร์โค้ด + แปลงจำนวนเป็นหน่วยหลัก (ชิ้น)
        # unit_price ไม่แปลง เพราะเป็นราคาต่อชิ้น (หน่วยหลัก) เสมอ ไม่ใช่ราคาต่อหน่วยบาร์โค้ด
        if self.barcode_obj_id:
            self.product = self.barcode_obj.product
            factor = getattr(self.barcode_obj, 'conversion_factor', 1) or 1
            self.quantity_ordered = self.quantity_unit * factor
        else:
            self.quantity_ordered = self.quantity_unit

        # 🔥 Logic: ถ้าไม่ได้ระบุราคา (ใส่ 0) ให้วิ่งไปดูราคาทุนจาก Supplier
        if self.unit_price == 0:
            try:
                # ค้นหาว่า Supplier เจ้านี้ ขายสินค้านี้ราคาเท่าไหร่
                match = ProductSupplier.objects.filter(
                    supplier=self.purchase_order.supplier,
                    product=self.product
                ).first()
                
                po = self.purchase_order
                if match and match.latest_buy_price > 0:
                    if match.currency == po.currency:
                        self.unit_price = match.latest_buy_price # เจอ! ใช้ราคาจาก Supplier (สกุลเดียวกับใบ)
                    else:  # คนละสกุล -> แปลงเป็นบาทแล้วเป็นสกุลของใบด้วยเรทของใบ
                        self.unit_price = (match.price_thb / (po.exchange_rate or 1)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
                else:
                    # ไม่เจอ ใช้ราคากลาง (บาท) แปลงเป็นสกุลของใบ
                    self.unit_price = (Decimal(self.product.buy_price or 0) / (po.exchange_rate or 1)).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
            except:
                pass
        super().save(*args, **kwargs)
        
# ✅ 3. เพิ่ม Class ใหม่: PurchasePaymentLog (บันทึกการจ่ายเงิน)
# (วางต่อท้าย PurchaseItem ได้เลยครับ)

class PurchasePaymentLog(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='payment_logs')
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="ยอดที่จ่าย",
                                 help_text="เป็นสกุลเงินของใบสั่งซื้อ")
    # เรทตอนจ่ายจริง (กรอกเองทุกครั้ง ไม่ดึงจากใบสั่งซื้อ) — สมุดบัญชีลงเป็นบาท = ยอดที่จ่าย x เรทนี้
    exchange_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
                                        validators=[MinValueValidator(Decimal('0.0001'))],
                                        verbose_name="ExRate", help_text="เรทตอนจ่ายจริง บาทต่อ 1 หน่วยเงิน (บาท = 1)")
    payment_date = models.DateField(default=datetime.date.today, verbose_name="วันที่จ่าย")
    notes = models.CharField(max_length=200, blank=True, verbose_name="หมายเหตุ/เลขที่สลิป")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name="ผู้บันทึก")
    bank_account = models.ForeignKey('BankAccount', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+', verbose_name="สมุดบัญชี")
    # ติ๊กออก = จ่ายค่าอื่นที่ไม่ใช่ค่าสินค้า (ค่าขนส่ง ฯลฯ) — ไม่นับเป็นยอดซื้อตอนคำนวณค่าคอมมิชชั่นฝั่งซื้อ (A8)
    is_product = models.BooleanField(default=True, verbose_name="สินค้า")
    # ชำระครบหลายใบพร้อมกัน (action A3/A4) = เงินก้อนเดียว — สมุดบัญชีรวมเป็น 1 รายการ (rebuild_payment_batch)
    batch_ref = models.CharField(max_length=32, blank=True, default='', db_index=True, editable=False)

    def __str__(self): return f"{self.amount}"

    def save(self, *args, **kwargs):
        po = self.purchase_order
        if po.currency == 'THB':
            self.exchange_rate = Decimal('1')
        elif not self.exchange_rate or self.exchange_rate == 1:
            # สกุลต่างประเทศต้องระบุเรทตอนจ่ายจริงทุกครั้ง — ไม่เดาจากเรทของใบ/ครั้งก่อน
            raise ValidationError({'exchange_rate': f"ต้องกรอก ExRate ตอนจ่าย ({po.currency})"})
        super().save(*args, **kwargs)

    @property
    def amount_thb(self):
        """ยอดที่จ่ายเป็นบาท (ลงสมุดบัญชี)"""
        return round_money((self.amount or 0) * (self.exchange_rate or 1))

class PurchaseReceiptLog(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='receipt_logs')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้าที่รับ")
    barcode_obj = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ด/หน่วยที่รับ")
    quantity_received = models.PositiveIntegerField(verbose_name="จำนวนที่รับครั้งนี้ (ตามหน่วยที่เลือก)")
    supplier_invoice = models.CharField(max_length=100, blank=True, verbose_name="เลข Invoice/ใบส่งของ Supplier")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    received_date = models.DateTimeField(auto_now_add=True, verbose_name="วันเวลาที่บันทึก")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name="ผู้บันทึก")
    def save(self, *args, **kwargs):
        if self.barcode_obj_id and not self.product_id:
            self.product = self.barcode_obj.product

        # factor = จำนวนชิ้นต่อหน่วยบาร์โค้ด (เช่น แพ็ค=6, ชิ้น=1)
        factor = getattr(self.barcode_obj, 'conversion_factor', 1) or 1

        is_new = self.pk is None
        if is_new:
            diff = self.quantity_received
        else:
            old_qty = PurchaseReceiptLog.objects.values_list('quantity_received', flat=True).get(pk=self.pk)
            diff = self.quantity_received - old_qty

        if diff != 0:
            diff_pieces = diff * factor
            self.product.stock_quantity += diff_pieces
            self.product.save(update_fields=['stock_quantity'])
            item = PurchaseItem.objects.get(purchase_order=self.purchase_order, product=self.product)
            item.quantity_received += diff_pieces  # สะสมเป็นชิ้นเสมอ ให้ตรงกับ quantity_ordered
            item.save(update_fields=['quantity_received'])

        super().save(*args, **kwargs)
        self.purchase_order.update_status()

# --- ย้ายออกมานอก Class และจัดแนวแถวให้ตรงกัน ---
@receiver(post_delete, sender=PurchaseReceiptLog)
def handle_receipt_deletion(sender, instance, **kwargs):
    factor = getattr(instance.barcode_obj, 'conversion_factor', 1) or 1
    qty_pieces = instance.quantity_received * factor

    instance.product.stock_quantity -= qty_pieces
    instance.product.save()
    try:
        item = PurchaseItem.objects.get(purchase_order=instance.purchase_order, product=instance.product)
        item.quantity_received -= qty_pieces
        item.save()
    except:
        pass
    instance.purchase_order.update_status()

# 7. ระบบเอกสารสั่งขาย
class SalesOrder(models.Model):
    STATUS_CHOICES = [('Draft','ร่าง'),('Confirmed','ยืนยัน'),('Shipped','ส่งบางส่วน'),('Completed','ปิดงาน/ครบถ้วน'),('Cancelled','ยกเลิก')]
    so_number = models.CharField(max_length=50, unique=True, editable=False)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    po_no_customer = models.CharField(max_length=100, blank=True, verbose_name="เลข PO ลูกค้า")
    vat_percent = models.DecimalField(max_digits=5, decimal_places=2, default=7.00, verbose_name="VAT (%)") 
    order_date = models.DateField(default=datetime.date.today,db_index=True)
    status = models.CharField(max_length=20, default='Draft', choices=STATUS_CHOICES)
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="วันที่ยกเลิก")

    @property
    def total_items_price(self):
        # ✅ ตอนนี้เรียก item.total_price ได้แล้ว เพราะเราสร้างไว้ข้างบน
        return sum(item.total_price for item in self.items.all())

    @property
    def vat_amount(self):
        return (self.total_items_price * self.vat_percent) / 100

    @property
    def grand_total(self):
        return self.total_items_price + self.vat_amount

    @property
    def credited_total(self):
        # ยอดใบลดหนี้ (รวม VAT) ของใบสั่งขายนี้ — หักออกจากยอดที่ต้องเก็บเงิน
        if not self.pk:
            return Decimal('0')
        return self.credit_notes.aggregate(t=Sum('grand_total'))['t'] or Decimal('0')

    @property
    def balance_due(self):
        # ยอดค้างรับ = ยอดสุทธิ - ใบลดหนี้ - ยอดที่รับเงินมาแล้ว
        total_paid = sum(p.amount for p in self.payments.all()) if hasattr(self, 'payments') else 0
        return self.grand_total - self.credited_total - total_paid
    
    def __str__(self):
        return self.so_number
    
    def update_status(self):
        """เรียกเมื่อมีการเปลี่ยนแปลง DeliveryLog"""
        if self.status in ('Completed', 'Cancelled'):
            return
        total_ordered = self.items.aggregate(t=Sum('quantity_ordered'))['t'] or 0
        total_shipped = self.items.aggregate(t=Sum('quantity_shipped'))['t'] or 0

        if total_ordered > 0 and total_shipped >= total_ordered:
            self.status = 'Completed'
        elif total_shipped > 0:
            self.status = 'Shipped'
        else:
            self.status = 'Confirmed'
        self.save(update_fields=['status'])

    def save(self, *args, **kwargs):
        # เลขที่ SO ใช้เดือนตาม "วันเปิดใบ" — แก้วันเปิดใบข้ามเดือน -> ออกเลขใหม่ต่อท้ายลำดับของเดือนนั้น
        update_fields = kwargs.get('update_fields')
        if not self.so_number:
            self.so_number = generate_number('SO', SalesOrder, 'so_number', self.order_date)
        elif self.pk and self.order_date and (update_fields is None or 'order_date' in update_fields):
            # เทียบกับวันเปิดใบเดิมใน DB — ออกเลขใหม่เฉพาะตอน "แก้วันที่ข้ามเดือน" จริงๆ
            # (ใบเก่าที่เลขเดือนไม่ตรงอยู่แล้ว กดบันทึกเฉยๆ เลขไม่เปลี่ยน)
            old_date = SalesOrder.objects.filter(pk=self.pk).values_list('order_date', flat=True).first()
            new_month = _as_date(self.order_date).strftime('%Y%m')
            if (old_date and old_date.strftime('%Y%m') != new_month
                    and number_month(self.so_number) not in (None, new_month)):
                self.so_number = generate_number('SO', SalesOrder, 'so_number', self.order_date)
                if update_fields is not None:
                    kwargs['update_fields'] = set(update_fields) | {'so_number'}
        # บันทึกวันที่ยกเลิก (สำหรับหน้าประวัติสินค้า)
        if self.status == 'Cancelled':
            if not self.cancelled_at:
                self.cancelled_at = timezone.now()
        else:
            self.cancelled_at = None
        super().save(*args, **kwargs)

    class Meta: verbose_name_plural = "S2. ใบสั่งขาย (Sales)"

    # ✅ เพิ่มสถานะการเงิน
    payment_status = models.CharField(
        max_length=20,
        choices=[
            ('Unpaid', '🔴 ยังไม่รับเงิน'),
            ('Partial', '🟠 รับเงินบางส่วน'),
            ('FACTORED', '🔵 ขายแฟคตอริ่งแล้ว'),
            ('Paid', '🟢 รับเงินครบแล้ว'),
            ('SETTLED', '⚪ ปิดยอดกรณีพิเศษ'),
        ],
        default='Unpaid',
        verbose_name="สถานะการรับเงิน"
    )

    # ✅ แก้ฟังก์ชันคำนวณ
    def update_payment_status(self, today=None):
        # ขายแฟคตอริ่ง: แถวส่วนที่เหลือ (REMAINDER) ที่วันรับเงินยังไม่ถึง = แฟคตอริ่งยังจ่ายไม่ครบ
        # -> ยอดครบเพราะนับส่วนนั้น = "ขายแฟคตอริ่งแล้ว" ไม่ใช่ "รับเงินครบแล้ว" (ค่าธรรมเนียม/ดอกเบี้ยไม่เกี่ยว)
        # วันรับเงินมาถึง -> refresh_factored_payment_status() (middleware) เปลี่ยนเป็นรับเงินครบแล้ว
        if self.payment_status == 'SETTLED':  # ปิดยอดกรณีพิเศษ = ตัดจบเอง ไม่คำนวณทับ
            return
        today = today or timezone.localdate()
        total_received = self.payments.aggregate(Sum('amount'))['amount__sum'] or Decimal(0)
        pending = (self.payments.filter(factoring_role='REMAINDER', payment_date__gt=today)
                   .aggregate(t=Sum('amount'))['t'] or Decimal(0))
        owed = round_money(self.grand_total - self.credited_total)

        if total_received - pending >= owed:
            self.payment_status = 'Paid'
        elif pending and total_received >= owed:
            self.payment_status = 'FACTORED'
        elif total_received > 0:
            self.payment_status = 'Partial'
        else:
            self.payment_status = 'Unpaid'

        self.save(update_fields=['payment_status'])
        
    def get_balance_due_display(self):
        # ทำให้ออกมาเป็นตัวอักษรพร้อมคอมม่าและทศนิยม 2 ตำแหน่ง
        return f"{self.balance_due:,.2f} บาท"

# --- 3. ตารางประวัติการรับเงิน (SalesPayment) ---
class SalesPayment(models.Model):
    order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='payments')
    payment_date = models.DateField(default=datetime.date.today, verbose_name="วันที่รับเงิน")
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="ยอดเงินที่รับ")
    remark = models.CharField(max_length=200, blank=True, null=True, verbose_name="หมายเหตุ")
    evidence = models.ImageField(upload_to='payment_evidence/', blank=True, null=True, verbose_name="หลักฐานการโอน")
    bank_account = models.ForeignKey('BankAccount', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+', verbose_name="สมุดบัญชี")
    # แถวที่ action "ขายแฟคตอริ่ง" สร้าง: ADVANCE = เบิกล่วงหน้า, REMAINDER = ส่วนที่เหลือตอนลูกค้าจ่าย
    FACTORING_ROLES = [('ADVANCE', 'เบิกล่วงหน้า'), ('REMAINDER', 'ส่วนที่เหลือ')]
    factoring_role = models.CharField(max_length=10, choices=FACTORING_ROLES, blank=True, default='',
                                      editable=False, verbose_name="แฟคตอริ่ง")
    # เก็บไว้ที่แถว REMAINDER: วันที่ลูกค้าจ่าย (จบการคิดดอกเบี้ย) + อัตราดอกเบี้ย ณ วันที่ทำรายการ
    factoring_customer_paid_date = models.DateField(null=True, blank=True, editable=False)
    # วันครบกำหนดตอนขาย (ไม่เปลี่ยนตามวันลูกค้าจ่ายจริง) — หักดอกเบี้ยทันทีคิดถึงวันนี้ ลูกค้าจ่ายก่อน/หลัง
    # แฟคตอริ่งคืน (ค่าโอนสิทธิส่งคืน) / เก็บเพิ่ม ตอนลูกค้าจ่าย
    factoring_due_date = models.DateField(null=True, blank=True, editable=False)
    factoring_rate = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True, editable=False)
    # เก็บไว้ที่แถว ADVANCE: % ค่าธรรมเนียม ณ วันที่ทำรายการ (คิดจากยอดขาย หักออกตอนโอนเงินเบิกเข้าบัญชีที่ผูก)
    factoring_fee_percent = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True, editable=False)
    # ยอดที่แถวนี้โอนต่อจากบัญชีแฟคตอริ่งเข้าบัญชีที่ผูก (หลังหักค่าธรรมเนียม/ดอกเบี้ย/DC-Rebate)
    # สมุดบัญชีรวมยอดนี้เป็น 1 รายการโอนต่อบัญชีต่อวัน (rebuild_factoring_transfers) เหมือนสมุดบัญชีจริง
    factoring_net = models.DecimalField(max_digits=18, decimal_places=4, default=0, editable=False)
    # เก็บไว้ที่แถว ADVANCE: หักดอกเบี้ยทันทีวันเงินเบิกเข้า (True) หรือหักตอนลูกค้าจ่าย (False) ณ วันที่ทำรายการ
    factoring_interest_upfront = models.BooleanField(default=False, editable=False)
    # ยอดค่าธรรมเนียม (แถว ADVANCE) / ดอกเบี้ย (แถว ADVANCE ถ้าหักทันที, แถว REMAINDER ถ้าหักภายหลัง) ที่คำนวณแล้ว
    # สมุดบัญชีแฟคตอริ่งรวมเป็นก้อนเดียวต่อวัน (rebuild_factoring_charges) เหมือนเอกสารของแฟคตอริ่ง
    factoring_fee = models.DecimalField(max_digits=18, decimal_places=4, default=0, editable=False)
    factoring_interest = models.DecimalField(max_digits=18, decimal_places=4, default=0, editable=False)
    # ชำระครบหลายใบพร้อมกัน (action A3/A4) = เงินก้อนเดียว — สมุดบัญชีรวมเป็น 1 รายการ (rebuild_payment_batch)
    batch_ref = models.CharField(max_length=32, blank=True, default='', db_index=True, editable=False)
    # รายการหัก DC/Rebate ที่สร้างจาก A5 (1 แถวต่อรายการส่งของ + ประเภท) และรอบเดือนที่เลือกให้หัก
    DEDUCTION_KINDS = [('DC', 'DC'), ('REBATE', 'Rebate')]
    deduction_log = models.ForeignKey('SalesDeliveryLog', on_delete=models.CASCADE, null=True, blank=True,
                                      related_name='deductions', editable=False)
    deduction_kind = models.CharField(max_length=10, choices=DEDUCTION_KINDS, blank=True, default='',
                                      editable=False, verbose_name="หัก")
    deduct_month = models.DateField(null=True, blank=True, editable=False, db_index=True,
                                    verbose_name="หักรอบเดือน")
    # รับเงินจาก action "รับเงินตามยอดค้าง" ใน A1/A2 — ผูกใบ IV ไว้ให้ตัดยอดใบนั้นก่อน (ว่าง = ตัดใบเก่าสุดก่อน)
    receipt = models.ForeignKey('SalesReceipt', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='payments', editable=False, verbose_name="ใบเสร็จ/ใบกำกับ")

    def __str__(self):
        return f"รับเงิน {self.amount:,.2f}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # บันทึกเสร็จ ให้ไปอัปเดตสถานะที่ใบสั่งขายทันที
        self.order.update_payment_status()

#ดักจับ ถ้ามีการ ลบประวัติการรับเงินออก ให้ไปอัปเดตสถานะที่ใบสั่งขาย และสถานะใน C6 ด้วยเช่นกัน
@receiver(post_delete, sender=SalesPayment)
def unlock_shipment_accounting(sender, instance, **kwargs):
    """
    เมื่อมีการลบประวัติการรับเงิน/หักออก (SalesPayment)
    ระบบจะพยายามปลดล็อกสถานะใน C6 (ShipmentAccounting) ให้อัตโนมัติ
    """
    remark = instance.remark or ""
    # 🔍 ค้นหา ID อ้างอิงจาก Remark
    match = re.search(r"\[REF-ID:(\d+)\]", remark)
    if match:
        shipment_id = match.group(1)
        try:
            # ดึงรายการ Shipment ต้นทางขึ้นมา
            ship = ShipmentAccounting.objects.get(id=shipment_id)
            
            # เช็คว่ารายการที่ลบคืออะไร แล้วปลดล็อกตัวนั้น
            if "ยอดส่งสินค้า" in remark:
                ship.is_revenue_confirmed = False
            elif "DC" in remark:
                ship.is_dc_confirmed = False
            elif "Rebate" in remark:
                ship.is_rebate_confirmed = False
                
            ship.save() # บันทึกเพื่อให้หน้า C6 กลับเป็นสีแดง
        except Exception:
            pass
    order = instance.order
    if "สินค้า" in remark or "หัก" in remark:
        from .models import SalesDeliveryLog
        shipments = SalesDeliveryLog.objects.filter(sales_order=order)
        
        for ship in shipments:
            if "DC" in remark and ship.is_dc_confirmed:
                if abs(ship.dc_amount) == abs(instance.amount):
                    ship.is_dc_confirmed = False
                    ship.save()
                    break
            elif "Rebate" in remark and ship.is_rebate_confirmed:
                if abs(ship.rebate_amount) == abs(instance.amount):
                    ship.is_rebate_confirmed = False
                    ship.save()
                    break

# --- 4. Proxy Model สำหรับหน้า C3 (Income Report) ---
class IncomeReport(SalesOrder):
    class Meta:
        proxy = True
        verbose_name = "A4. สรุปรายรับ (SO Report)"
        verbose_name_plural = "A4. สรุปรายรับ (SO Report)"

    @property
    def grand_total(self):
        # 1. หายอดรวมสินค้าทั้งหมด (Subtotal)
        subtotal = sum(item.total_price for item in self.items.all()) if hasattr(self, 'items') else 0
        # 2. ดึงค่า % VAT มาจากฟิลด์ (ถ้าไม่มีหรือเป็น None ให้เป็น 0)
        vat_p = getattr(self, 'vat_percent', 0) or 0
        # 3. คำนวณยอดรวมสุทธิที่รวมภาษีแล้ว
        total_with_vat = subtotal + (subtotal * vat_p / 100)
        
        return total_with_vat

    @property
    def total_paid(self):
        # คำนวณยอดที่รับชำระมาแล้ว (สมมติว่ามี Model เก็บการรับเงิน)
        total = sum(p.amount for p in self.payments.all()) if hasattr(self, 'payments') else 0
        return total

    @property
    def balance_due(self):
        # ยอดค้างรับ = ยอดรวมสุทธิ - ใบลดหนี้ - ยอดที่จ่ายแล้ว
        return self.grand_total - self.credited_total - self.total_paid

class SalesItem(models.Model):
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(
        Product, 
        on_delete=models.CASCADE, 
        related_name='sales_items', # ห้ามลบตัวนี้เด็ดขาด!
        null=True,   
        blank=True   
    )
    quantity_shipped = models.PositiveIntegerField(default=0, verbose_name="ส่งสะสม")
    bom = models.ForeignKey(
        'BOM', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        verbose_name="สูตรผลิต"
    )
    barcode_obj = models.ForeignKey(ProductBarcode, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="บาร์โค้ด/หน่วยขาย")
    # ช่องคีย์หลัก (คีย์ได้ทั้ง 10 ชิ้น หรือ 10 แพ็ค)
    quantity_unit = models.PositiveIntegerField(default=1, verbose_name="จำนวนที่สั่ง")
    # ช่องผลลัพธ์ (Readonly ใน Admin) สำหรับ Pending Out
    quantity_ordered = models.PositiveIntegerField(default=0, verbose_name="จำนวนรวม (ชิ้น)")

    # ✅ เพิ่ม 2 ฟิลด์นี้เพื่อทำ auto production ค่ะ
    auto_produce = models.BooleanField(default=False, verbose_name="ผลิตทันที (Auto PD)")
    is_produced = models.BooleanField(default=False, editable=False) # เก็บไว้หลังบ้านกันสร้างซ้ำ

# ✅ 1. เพิ่มฟิลด์จริงลงฐานข้อมูล (เพื่อใช้เก็บราคาที่อาจจะโดนแก้ไข)
    # 4 ตำแหน่งให้ตรงกับราคาสัญญา (contract_price) ที่เติมให้อัตโนมัติ
    sale_price = models.DecimalField(
        max_digits=14, 
        decimal_places=4, 
        default=0, 
        verbose_name="ราคาขาย"
    )

    quantity_shipped = models.PositiveIntegerField(default=0, verbose_name="ส่งสะสม")
    auto_produce = models.BooleanField(default=False, verbose_name="ผลิตทันที (Auto PD)")
    is_produced = models.BooleanField(default=False, editable=False)

    @property
    def total_price(self):
        """
        ใช้สำหรับแสดงผลราคารวมในหน้า Admin 
        โดยไล่ลำดับ: ราคาที่ระบุเอง > ราคาสัญญา > ราคามาตรฐาน
        """
        # 1. เช็คราคาจากฟิลด์ตัวเองก่อน
        price = self.sale_price
        
        # 2. ถ้าเป็น 0 หรือไม่ได้ระบุ ให้ลองหา 'ราคาสัญญา' หรือ 'ราคามาตรฐาน' มาโชว์เผื่อไว้
        if not price or price <= 0:
            from .models import CustomerProductContract
            contract = CustomerProductContract.objects.filter(
                customer=self.sales_order.customer,
                product=self.product
            ).first()
            
            if contract:
                price = contract.contract_price
            else:
                price = self.product.sale_price if self.product else 0
        
        qty = self.quantity_ordered or 0
        return price * qty

    def save(self, *args, **kwargs):
        # 🎯 ขั้นที่ 1: จัดการข้อมูลสินค้าและจำนวน (Priority: Barcode > Product)
        if self.barcode_obj:
            # ดึงสินค้าจากบาร์โค้ดมาใส่ในช่อง product ทันที
            self.product = self.barcode_obj.product
            
            # คำนวณจำนวนตามตัวคูณ
            factor = getattr(self.barcode_obj, 'conversion_factor', 1) or 1
            self.quantity_ordered = self.quantity_unit * factor
            
            # เลือก BOM ตามบาร์โค้ด + ลูกค้าของ SO (ถ้าว่าง)
            if not self.bom:
                self.bom = pick_bom(self.product, self.barcode_obj, self.sales_order.customer_id)
        else:
            # กรณีไม่มีบาร์โค้ด (เลือกสินค้าเอง)
            self.quantity_ordered = self.quantity_unit
            # สูตรของลูกค้ารายนี้ > สูตรทุกลูกค้า (ล่าสุด)
            if self.product and not self.bom:
                self.bom = pick_bom(self.product, None, self.sales_order.customer_id)

        # 🎯 ขั้นที่ 2: จัดการเรื่องราคา (ดึงจากสัญญา T2.1)
        # เช็คว่ามี product หรือยัง (ป้องกันพังถ้ากรอกไม่ครบ)
        if self.product and (not self.sale_price or self.sale_price == 0):
            from .models import CustomerProductContract
            
            contract = CustomerProductContract.objects.filter(
                customer=self.sales_order.customer,
                product=self.product
            ).first()

            # ราคาต่อชิ้น (Contract หรือ Standard)
            base_unit_price = contract.contract_price if contract else (self.product.sale_price or 0)
            
            # คำนวณราคาตามหน่วยที่ขาย
            factor = self.barcode_obj.conversion_factor if self.barcode_obj else 1
            self.sale_price = base_unit_price * factor
        
        # 🎯 ขั้นสุดท้าย: บันทึกข้อมูล
        super().save(*args, **kwargs)

class SalesDeliveryLog(models.Model):
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='delivery_logs')
    barcode_obj = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ด/แพ็คเกจ")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้าที่ส่ง")
    # ติดลบได้เฉพาะแถว "รับคืนจากใบลดหนี้" (credit_note_item) — แถวส่งของปกติเป็นบวกเสมอ
    quantity_shipped = models.IntegerField(verbose_name="จำนวน")
    shipping_no = models.CharField(max_length=100, blank=True, verbose_name="เลขใบขนส่ง/MB Invoice")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    shipped_date = models.DateTimeField(
        default=timezone.now, db_index=True,
        verbose_name="วันที่ส่งของ"
    )
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name="ผู้บันทึก")
    dc_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="ยอดหัก DC")
    rebate_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="ยอดหัก Rebate")
    shipment_value = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name="ยอดรวมสินค้า (ก่อนหัก)")
    payment_due_date = models.DateField(blank=True, null=True, verbose_name="วันกำหนดรับเงิน")
    is_barcode_locked = models.BooleanField(default=False, verbose_name='ล็อค')
    is_revenue_confirmed = models.BooleanField(default=False, verbose_name="Paid")
    is_dc_confirmed = models.BooleanField(default=False, verbose_name="DC")
    is_rebate_confirmed = models.BooleanField(default=False, verbose_name="Rebate")
    confirmed_date = models.DateTimeField(null=True, blank=True)
    # 🎯 ฟิลด์อ้างอิงการจ่ายเงิน (ถ้ามี)
    payment_note = models.CharField(max_length=255, blank=True, verbose_name="หมายเหตุการจ่าย")
    # แถวที่เกิดจากใบลดหนี้ (รับคืน/ลดยอด) — จำนวน/มูลค่าติดลบ ให้สต็อก DC/Rebate/ยอดสัญญา ลดตามอัตโนมัติ
    # แต่ไม่นับเป็น "การส่งของ" (ไม่แตะยอดส่งสะสมของใบสั่งขาย ไม่ออกใบ IV ไม่โชว์ในแผงส่งของ)
    credit_note_item = models.OneToOneField(
        'CreditNoteItem', null=True, blank=True, on_delete=models.CASCADE,
        related_name='delivery_log', editable=False, verbose_name="ใบลดหนี้")

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        # auto-derive product from barcode
        if self.barcode_obj_id and not self.product_id:
            self.product = self.barcode_obj.product

        # factor = จำนวนชิ้นต่อหน่วยบาร์โค้ด (เช่น โหล=12, ชิ้น=1)
        factor = getattr(self.barcode_obj, 'conversion_factor', 1) or 1

        # ผลต่างจำนวนที่ส่ง — รองรับทั้งสร้างแถวใหม่และแก้ไขแถวเดิม (ก่อนหน้านี้ทำงานแค่ตอนสร้างใหม่
        # ทำให้แก้จำนวนในแถวเดิมแล้วสต็อก/ยอดสะสม/สถานะใบไม่อัพเดทตาม)
        if is_new:
            diff = self.quantity_shipped
            shipped_date_changed = True
        else:
            old_qty, old_shipped_date = SalesDeliveryLog.objects.values_list(
                'quantity_shipped', 'shipped_date'
            ).get(pk=self.pk)
            diff = self.quantity_shipped - old_qty
            shipped_date_changed = old_shipped_date != self.shipped_date

        # --- 🚀 [LOGIC เดิมของเปรม] ---
        # 1. สมองกล: ปรับสต็อกจริงตามผลต่าง (เป็นชิ้น)
        if diff != 0:
            qty_pieces = diff * factor
            self.product.stock_quantity -= qty_pieces
            self.product.save()

        # 2. สมองกล: สะสมยอดส่งในใบ SO ตามผลต่าง
        # quantity_shipped ใน SalesItem ต้องเป็น "ชิ้น" เสมอ ให้ตรงกับ quantity_ordered
        # (เดิมสะสมเป็นหน่วยบาร์โค้ดดิบๆ ทำให้ยอดค้างส่ง/สต็อกคาดการณ์ผิดเมื่อ factor != 1 — แก้แล้ว)
        qs = SalesItem.objects.filter(sales_order=self.sales_order, product=self.product)
        if self.barcode_obj_id:
            item = qs.filter(barcode_obj=self.barcode_obj).first() or qs.first()
        else:
            item = qs.first()
        if item and diff != 0 and not self.credit_note_item_id:
            item.quantity_shipped += diff * factor  # ชิ้น
            item.save()
        # --- 🛑 [จบ LOGIC เดิม] ---

        # --- 2. [คำนวณเงินแยกถัง — คำนวณใหม่ทุกครั้งให้ตรงกับ quantity_shipped ปัจจุบันเสมอ] ---
        if item:
            # sale_price คือราคาต่อหน่วยบาร์โค้ด (โหล/ชิ้น) × จำนวนที่ส่ง (หน่วยบาร์โค้ด)
            self.shipment_value = item.sale_price * self.quantity_shipped
            self.sync_dc_rebate_from_contract()

        # --- 3. [คำนวณวันจ่ายเงินตามรอบบัญชี — อิงจาก "วันที่ส่งของจริง" (shipped_date) เสมอ
        # ไม่ใช่วันที่กดบันทึก เพราะลูกค้านับเครดิตจากวันที่ได้รับของจริง — คำนวณใหม่ทุกครั้งที่
        # shipped_date เปลี่ยน (ไม่ใช่แค่ตอนสร้างแถวใหม่) เผื่อแก้วันที่ย้อนหลัง (ดู
        # SalesOrderAdmin.ship_batch_view → edit_batch_date) ---
        if (is_new or shipped_date_changed) and self.sales_order.customer:
            ref_date = self.shipped_date.date() if hasattr(self.shipped_date, 'date') else self.shipped_date
            self.payment_due_date = self.sales_order.customer.compute_payment_due_date(ref_date)

        # บันทึกลงฐานข้อมูลจริง
        super().save(*args, **kwargs)
        self.sales_order.update_status()

    @property
    def total_with_vat(self):
        # ยอดรับเงินจริง = (ยอดสินค้า - ยอดหัก DC - ยอดหัก Rebate) + VAT
        net_before_vat = self.shipment_value - self.dc_amount - self.rebate_amount
        vat_p = self.sales_order.vat_percent or 0
        return net_before_vat * (1 + (vat_p / 100))

    def sync_dc_rebate_from_contract(self):
        """ดึงข้อมูล DC/Rebate จากสัญญา (T2 Price List) ปัจจุบันมาคำนวณแยกเก็บเป็น "บาท"
        ไว้ในคอลัมน์ dc_amount/rebate_amount ของแถวนี้ (ไม่ save)"""
        from .models import CustomerProductContract
        contract = CustomerProductContract.objects.filter(
            customer=self.sales_order.customer,
            product=self.product
        ).first()

        if contract:
            self.dc_amount = self.shipment_value * (contract.dc_percent / 100)
            self.rebate_amount = self.shipment_value * (contract.rebate_percent / 100)
        else:
            self.dc_amount = 0
            self.rebate_amount = 0

@receiver(post_delete, sender=SalesDeliveryLog)
def handle_delivery_deletion(sender, instance, **kwargs):
    # ห้ามใช้ instance.barcode_obj ตรงๆ: ตอนลบสินค้า (CASCADE) บาร์โค้ดถูกลบไปก่อนแล้ว -> DoesNotExist -> 500
    barcode = ProductBarcode.objects.filter(pk=instance.barcode_obj_id).first() if instance.barcode_obj_id else None
    factor = getattr(barcode, 'conversion_factor', 1) or 1
    qty_pieces = instance.quantity_shipped * factor

    # 1. คืนสต็อกสินค้า (เป็นชิ้น)
    if instance.product_id:
        try:
            instance.product.stock_quantity += qty_pieces
            instance.product.save()
        except Exception:
            pass
    if instance.credit_note_item_id:
        # แถวรับคืนจากใบลดหนี้ ไม่ได้นับเป็นยอดส่ง — คืนแค่สต็อกด้านบนพอ
        return

    # 2. หักยอดส่งสะสมใน SO (เป็นชิ้นเสมอ ให้ตรงกับ quantity_ordered)
    try:
        qs = SalesItem.objects.filter(sales_order_id=instance.sales_order_id, product_id=instance.product_id)
        if instance.barcode_obj_id:
            item = qs.filter(barcode_obj_id=instance.barcode_obj_id).first() or qs.first()
        else:
            item = qs.first()
        if item:
            item.quantity_shipped -= qty_pieces  # ชิ้น
            item.save()
    except Exception:
        pass
    
    # 🤖 ออโต้สถานะ
    so = instance.sales_order
    so.status = 'Shipped' if so.status == 'Completed' else so.status
    so.save(update_fields=['status'])
    so.update_status()


# ── ใบเสร็จรับเงิน (IV) ───────────────────────────────────────────────────────
# 1 รอบส่งของ (SalesOrder + วันที่ส่ง) = ใบเสร็จรับเงิน 1 ใบ สร้าง/อัปเดต/ลบอัตโนมัติ
# ผ่าน signal ของ SalesDeliveryLog — ผู้ใช้แก้ได้เฉพาะ "หมายเหตุ" กับ "วันครบกำหนด"
# เลขที่: ใช้ generate_number() ตัวเดียวกับ SO/PO ทุกอย่าง เปลี่ยนแค่ prefix เป็น IV
# => รูปแบบ IV-YYYYMM-0001 โดย YYYYMM = เดือนของวันที่ส่งของ (ไม่ใช่วันที่กดบันทึก)
class SalesReceipt(models.Model):
    receipt_number = models.CharField(max_length=50, unique=True, editable=False, verbose_name="เลขที่ใบเสร็จ")
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='receipts', editable=False, verbose_name="ใบสั่งขายอ้างอิง")
    shipped_date = models.DateField(db_index=True, editable=False, verbose_name="วันที่")
    due_date = models.DateField(null=True, blank=True, verbose_name="วันครบกำหนด")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    # ยอดเงิน cache ไว้ในแถว — หน้า list/Export ไม่ต้อง aggregate ใหม่ทีละแถว (กัน N+1)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="รวมเป็นเงิน")
    vat_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="ภาษีมูลค่าเพิ่ม")
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="ยอดรวมสุทธิ")
    created_at = models.DateTimeField(auto_now_add=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True, editable=False)
    # รอบส่งของถูกลบ/เปลี่ยนวันที่ -> ระบบ "ลบ" ใบเดิมทิ้ง (เลขที่ว่าง ใบถัดไปในเดือนนั้นใช้เลขนี้ต่อได้)
    # ยกเลิก = ผู้ใช้กดปุ่ม "ยกเลิก" ในหน้าใบเอง (cancel()) -> ค้างเลขเดิมไว้ในทะเบียน/รายงานภาษีขาย ไม่ใช้ซ้ำ
    # — 1 ใบสั่งขาย + 1 วัน มีใบที่ "ยังไม่ยกเลิก" ได้แค่ 1 ใบ
    is_cancelled = models.BooleanField(default=False, editable=False, db_index=True, verbose_name="ยกเลิก")
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="วันที่ยกเลิก")

    class Meta:
        verbose_name = "ใบเสร็จรับเงิน"
        verbose_name_plural = "A1. ใบเสร็จรับเงิน (Receipt)"
        ordering = ('-shipped_date', '-id')

    def __str__(self):
        return self.receipt_number

    def save(self, *args, **kwargs):
        if not self.receipt_number:
            self.receipt_number = generate_number('IV', SalesReceipt, 'receipt_number', self.shipped_date)
        super().save(*args, **kwargs)

    def cancel(self):
        """ยกเลิกใบ (ปุ่ม "ยกเลิก" ใน A1/A2 — ใบเสร็จกับใบกำกับ/ใบส่งของคือแถวเดียวกัน ยกเลิกพร้อมกัน)
        ค้างเลขเดิมไว้ ถ้ารอบส่งของยังอยู่ ระบบออกใบใหม่ (เลขใหม่) ให้รอบนั้นทันที แล้วย้ายรายการรับเงิน/
        ใบลดหนี้ที่ผูกใบเดิมไปผูกใบใหม่ — คืนค่าใบใหม่ (None = รอบส่งของไม่มีแล้ว)"""
        from django.db import transaction
        if self.is_cancelled:
            return None
        with transaction.atomic():
            self.is_cancelled = True
            self.cancelled_at = timezone.now()
            self.save(update_fields=['is_cancelled', 'cancelled_at', 'updated_at'])
            sync_receipts_for_sales_order(self.sales_order)
            new = self.sales_order.receipts.filter(is_cancelled=False, shipped_date=self.shipped_date).first()
            if new is not None:
                self.payments.update(receipt=new)
                self.credit_notes.update(receipt=new)
        return new


# ── ใบกำกับภาษี/ใบส่งของ ──────────────────────────────────────────────────────
# เป็น "มุมมอง/เมนูแยก" ของ SalesReceipt — แถวเดียวกัน เลขที่เดียวกัน (IV-YYYYMM-####)
# 1 รอบส่งของ = 1 ใบ, sync อัตโนมัติผ่าน signal ของ SalesDeliveryLog ตัวเดียวกับใบเสร็จ
# ต่างกันแค่หน้าพิมพ์ (เลย์เอาต์ใบส่งของ/ใบกำกับภาษี แทนใบเสร็จรับเงิน)
class SalesInvoice(SalesReceipt):
    class Meta:
        proxy = True
        verbose_name = "ใบกำกับภาษี/ใบส่งของ"
        verbose_name_plural = "A2. ใบกำกับภาษี/ใบส่งของ (Invoice)"


# ── สถานะรับเงินต่อใบ IV ──────────────────────────────────────────────────────
# รายการรับเงิน (SalesPayment) ผูกกับ SO -> รายการที่ผูกใบ IV (รับจาก action ใน A1/A2) ตัดใบนั้นก่อน
# ที่เหลือ (ยอดรับเงินจริง ไม่นับรายการหัก DC/Rebate + ใบลดหนี้ที่ไม่ได้อ้างอิงใบ) ไล่ตัดใบที่ครบกำหนดเก่าสุดก่อน
RECEIPT_PAY_STATES = [
    ('NOT_DUE', '⚪ ยังไม่ถึงกำหนด'),
    ('DUE_TODAY', '🟠 ครบกำหนดวันนี้'),
    ('OVERDUE', '🔴 เกินกำหนด'),
    ('PARTIAL', '🟡 รับบางส่วน'),
    ('FACTORED', '🔵 ขายแฟคตอริ่งแล้ว'),
    ('PAID', '🟢 รับเงินแล้ว'),
    ('SETTLED', '⚪ ปิดยอดกรณีพิเศษ'),
]


def receipt_payment_states(sales_order_ids, today=None):
    """{receipt_id: (state, ยอดคงค้าง, ยอดของใบ, วันครบกำหนด)} ของใบ IV ที่ไม่ยกเลิกทั้งหมดใน SO ที่ระบุ
    state: PAID / FACTORED / SETTLED / NOT_DUE / DUE_TODAY / OVERDUE (ยังค้างอยู่ — รับบางส่วน = 0 < ยอดคงค้าง < ยอดของใบ)
    ใบที่รายการส่งของทุกแถวติ๊ก Paid (is_revenue_confirmed — เช่นรายการเก่าก่อน 26 ก.ค. 2569) = รับเงินแล้ว
    FACTORED = ตัดยอดครบแล้วแต่เป็นใบ (หรือ SO) ที่ขายแฟคตอริ่ง และส่วนที่เหลือยังไม่ถึงวันรับเงิน (ยอดคงค้าง = 0)"""
    from django.db.models.functions import TruncDate
    today = today or timezone.localdate()
    so_ids = set(sales_order_ids)
    if not so_ids:
        return {}
    receipts = list(SalesReceipt.objects.filter(sales_order_id__in=so_ids, is_cancelled=False)
                    .values_list('id', 'sales_order_id', 'shipped_date', 'due_date', 'grand_total'))
    so_status = dict(SalesOrder.objects.filter(id__in=so_ids).values_list('id', 'payment_status'))
    pool = {so: Decimal(0) for so in so_ids}
    direct = {}
    for so, rid, total in (SalesPayment.objects.filter(order_id__in=so_ids, deduction_kind='')
                           .values('order_id', 'receipt_id').annotate(t=Sum('amount'))
                           .values_list('order_id', 'receipt_id', 't')):
        if rid:
            direct[rid] = (so, total or 0)
        else:
            pool[so] += total or 0
    # ขายแฟคตอริ่งแล้วแต่ส่วนที่เหลือยังไม่เข้า: ทั้ง SO (แถวไม่ผูกใบ) หรือเฉพาะใบ
    pending_fx = set(SalesPayment.objects.filter(order_id__in=so_ids, factoring_role='REMAINDER',
                                                 payment_date__gt=today).values_list('order_id', 'receipt_id'))
    pending_so = {so for so, rid in pending_fx if rid is None}
    pending_iv = {rid for so, rid in pending_fx if rid}
    cn_by_receipt = {}
    for so, rid, total in CreditNote.objects.filter(sales_order_id__in=so_ids).values_list(
            'sales_order_id', 'receipt_id', 'grand_total'):
        if rid:
            cn_by_receipt[rid] = cn_by_receipt.get(rid, Decimal(0)) + (total or 0)
        else:
            pool[so] += total or 0
    # รอบส่งของที่ยืนยันรับเงินครบทุกแถวแล้ว
    batch_flags = {}
    for so, day, confirmed in (SalesDeliveryLog.objects.filter(sales_order_id__in=so_ids, credit_note_item__isnull=True)
                               .annotate(day=TruncDate('shipped_date'))
                               .values_list('sales_order_id', 'day', 'is_revenue_confirmed')):
        batch_flags[(so, day)] = batch_flags.get((so, day), True) and confirmed

    owed_by = {rid: max((total or 0) - cn_by_receipt.get(rid, 0), Decimal(0))
               for rid, so, shipped, due, total in receipts}
    # รับเงินผูกใบ: ตัดใบนั้นก่อน ส่วนเกิน (หรือผูกใบที่ยกเลิกไปแล้ว) กลับเข้ากองกลางของ SO
    remaining = dict(owed_by)
    live = set(owed_by)
    for rid, (so, amount) in direct.items():
        if rid not in live:
            pool[so] += amount
            continue
        used = min(max(amount, Decimal(0)), remaining[rid])
        remaining[rid] -= used
        pool[so] += amount - used

    result = {}
    receipts.sort(key=lambda r: (r[3] or datetime.date.max, r[2], r[0]))
    for rid, so, shipped, due, total in receipts:
        owed = owed_by[rid]
        if so_status.get(so) == 'SETTLED':
            result[rid] = ('SETTLED', Decimal(0), owed, due)
            continue
        used = min(max(pool[so], Decimal(0)), remaining[rid])
        pool[so] -= used  # ใบที่ติ๊ก Paid ก็ตัดยอดด้วย (A5 ยืนยันรับเงินสร้างรายการรับเงินไว้) — ไม่ให้ล้นไปใบถัดไป
        if batch_flags.get((so, shipped)):
            result[rid] = ('FACTORED' if (rid in pending_iv or so in pending_so) else 'PAID', Decimal(0), owed, due)
            continue
        left = round_money(remaining[rid] - used)
        if left <= 0:
            state = 'FACTORED' if (rid in pending_iv or so in pending_so) else 'PAID'
        elif not due or due > today:
            state = 'NOT_DUE'
        elif due == today:
            state = 'DUE_TODAY'
        else:
            state = 'OVERDUE'
        result[rid] = (state, max(left, Decimal(0)), owed, due)
    return result


# ── ใบลดหนี้ (CN) ─────────────────────────────────────────────────────────────
# ลดหนี้อ้างอิงใบกำกับภาษี/ใบส่งของ (IV) 1 ใบ — แต่ละรายการสร้าง SalesDeliveryLog จำนวนติดลบ 1 แถว (credit_note_item)
# เพื่อให้ สต็อก / DC / Rebate / ยอดสัญญา / รายงานที่รวมจาก log ลดตามเองทั้งหมด
# ยอด (รวม VAT) หักออกจากยอดค้างรับของใบสั่งขาย (SalesOrder.credited_total)
class CreditNote(models.Model):
    cn_number = models.CharField(max_length=50, unique=True, editable=False, verbose_name="เลขที่ใบลดหนี้")
    receipt = models.ForeignKey('SalesReceipt', on_delete=models.PROTECT, null=True, related_name='credit_notes',
                                verbose_name="ใบกำกับภาษี/ใบส่งของ")
    # ตั้งจากใบกำกับอัตโนมัติ (ใช้หักยอดค้างรับของใบสั่งขาย)
    sales_order = models.ForeignKey(SalesOrder, on_delete=models.PROTECT, related_name='credit_notes',
                                    editable=False, verbose_name="ใบสั่งขาย")
    doc_date = models.DateField(default=datetime.date.today, db_index=True, verbose_name="วันที่")
    reason = models.CharField(max_length=255, blank=True, verbose_name="สาเหตุการลดหนี้")
    # วันที่ 1 ของเดือนที่ให้หักจากยอดชำระของลูกค้า — ใบที่ขายแฟคตอริ่ง: แฟคตอริ่งหักจากส่วนที่เหลือของลูกค้าเดือนนี้
    deduct_month = models.DateField(null=True, blank=True, verbose_name="หักจากยอดชำระเดือน")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="มูลค่า")
    vat_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="ภาษีมูลค่าเพิ่ม")
    grand_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False, verbose_name="รวม")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, editable=False, verbose_name="ผู้บันทึก")
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    class Meta:
        verbose_name = "ใบลดหนี้"
        verbose_name_plural = "A9. ใบลดหนี้ (Credit Note)"
        ordering = ('-doc_date', '-id')

    def __str__(self):
        return self.cn_number

    def save(self, *args, **kwargs):
        if not self.cn_number:
            self.cn_number = generate_number('CN', CreditNote, 'cn_number')
        if self.receipt_id:
            self.sales_order_id = self.receipt.sales_order_id
        if self.deduct_month:
            self.deduct_month = self.deduct_month.replace(day=1)
        elif self.doc_date:
            self.deduct_month = _as_date(self.doc_date).replace(day=1)
        super().save(*args, **kwargs)

    def recalc_totals(self):
        subtotal = self.items.aggregate(t=Sum('amount'))['t'] or Decimal('0')
        vat_p = self.sales_order.vat_percent or Decimal('0')
        vat_amount = (subtotal * vat_p / Decimal('100')).quantize(Decimal('0.01'))
        self.subtotal, self.vat_amount, self.grand_total = subtotal, vat_amount, subtotal + vat_amount
        self.save(update_fields=['subtotal', 'vat_amount', 'grand_total'])
        self.sales_order.update_payment_status()


class CreditNoteItem(models.Model):
    credit_note = models.ForeignKey(CreditNote, on_delete=models.CASCADE, related_name='items')
    sales_item = models.ForeignKey('SalesItem', on_delete=models.PROTECT, related_name='credit_note_items', verbose_name="รายการในใบสั่งขาย")
    quantity = models.PositiveIntegerField(verbose_name="จำนวนลดหนี้")
    # 4 ตำแหน่งตาม SalesItem.sale_price ที่คัดลอกมา
    unit_price = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name="ราคา/หน่วย")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name="มูลค่า")

    class Meta:
        verbose_name = "รายการลดหนี้"
        verbose_name_plural = "รายการลดหนี้"

    def save(self, *args, **kwargs):
        # ราคาตามใบสั่งขาย (ต่อหน่วยบาร์โค้ด) ณ ตอนลดหนี้
        self.unit_price = self.sales_item.sale_price or Decimal('0')
        self.amount = (self.unit_price * self.quantity).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)
        self.sync_delivery_log()

    def sync_delivery_log(self):
        """สร้าง/อัปเดตแถวรับคืน (SalesDeliveryLog ติดลบ) ผ่าน .save() ปกติ — ได้ปรับสต็อก/DC/Rebate ครบ"""
        cn = self.credit_note
        si = self.sales_item
        shipped_at = timezone.make_aware(
            datetime.datetime.combine(cn.doc_date, datetime.time(10, 0)), timezone.get_current_timezone())
        log = SalesDeliveryLog.objects.filter(credit_note_item=self).first() or SalesDeliveryLog(
            credit_note_item=self, sales_order=cn.sales_order, user=cn.created_by)
        log.barcode_obj = si.barcode_obj
        log.product = si.product
        log.quantity_shipped = -self.quantity
        log.shipped_date = shipped_at
        log.notes = f"ลดหนี้ {cn.cn_number}"
        log.save()


@receiver(post_delete, sender=CreditNote)
def _refresh_payment_status_on_cn_delete(sender, instance, **kwargs):
    try:
        instance.sales_order.update_payment_status()
    except SalesOrder.DoesNotExist:
        pass


@receiver(models.signals.pre_save, sender=CreditNote)
def _cn_old_deduct_month(sender, instance, **kwargs):
    instance._old_deduct_month = (CreditNote.objects.filter(pk=instance.pk).values_list('deduct_month', flat=True)
                                  .first() if instance.pk else None)


@receiver(post_save, sender=CreditNote)
@receiver(post_delete, sender=CreditNote)
def _cn_factoring_resync(sender, instance, **kwargs):
    # ใบลดหนี้ของใบที่ขายแฟคตอริ่ง: แฟคตอริ่งหักจากส่วนที่เหลือของลูกค้าในเดือนที่เลือก -> คำนวณเดือนเก่า/ใหม่ใหม่
    try:
        customer_id = instance.sales_order.customer_id
    except SalesOrder.DoesNotExist:
        return
    if not SalesPayment.objects.filter(order_id=instance.sales_order_id).exclude(factoring_role='').exists():
        return
    for month in {instance.deduct_month, getattr(instance, '_old_deduct_month', None)} - {None}:
        resync_factoring_month(customer_id, month)


def _delivery_local_date(dt_value):
    """วันที่ (local) ของ shipped_date — ใช้เป็น key ของ 'รอบส่งของ'"""
    if hasattr(dt_value, 'date'):
        if timezone.is_aware(dt_value):
            return timezone.localtime(dt_value).date()
        return dt_value.date()
    return dt_value


def sync_receipts_for_sales_order(sales_order):
    """ทำให้ใบเสร็จของ SO นี้ตรงกับ SalesDeliveryLog ปัจจุบันเป๊ะ — 1 วันส่งของ = 1 ใบ

    รวม query ให้น้อยที่สุด: ดึง delivery log ทั้งหมดของ SO ครั้งเดียว + ใบเสร็จเดิมครั้งเดียว
    แล้ว group/คำนวณในหน่วยความจำ ไม่ยิง query ต่อรอบ
    - รอบที่ไม่มี log แล้ว (เช่นแก้วันส่งของยกรอบ / ลบรายการส่งของ) -> ลบใบทิ้ง เลขที่ว่างให้ใบถัดไปใช้ต่อ
      (ไม่ใช่ยกเลิก — ยกเลิกแบบค้างเลขไว้ทำจากปุ่มในหน้าใบ) ถ้าเป็นการย้ายวัน 1 รอบ -> รายการรับเงิน/ใบลดหนี้
      ที่ผูกใบเดิมย้ายไปผูกใบของวันใหม่; ย้ายไม่ได้ชัดเจนแต่มีใบลดหนี้อ้างอิง -> ลบไม่ได้ จึงยกเลิกแทน
    - วันครบกำหนด: ตั้งตอนสร้างใบใหม่ + รีเฟรชถ้ายังว่าง โดยอิง payment_due_date ที่
      SalesDeliveryLog.save() คำนวณจาก 'รอบบัญชี + เครดิตลูกค้า' ไว้แล้ว (แก้วันส่งของ ->
      log ถูก .save() ใหม่ -> เปลี่ยน key รอบ -> ได้ใบเสร็จใบใหม่พร้อมวันครบกำหนดที่คำนวณสด)
      หลังจากนั้นผู้ใช้ override เองได้ ระบบจะไม่ทับ
    """
    if not sales_order or not sales_order.pk:
        return

    logs = list(
        sales_order.delivery_logs.filter(credit_note_item__isnull=True)
        .select_related('barcode_obj', 'product')
        .order_by('shipped_date', 'id')
    )
    by_date = {}
    for log in logs:
        by_date.setdefault(_delivery_local_date(log.shipped_date), []).append(log)

    existing = {r.shipped_date: r for r in sales_order.receipts.filter(is_cancelled=False)}

    stale = [r for dt, r in existing.items() if dt not in by_date]
    new_dates = [dt for dt in by_date if dt not in existing]
    # เปลี่ยนวันส่ง 1 รอบ (ใบเก่า 1 -> วันใหม่ 1) -> รายการรับเงิน/ใบลดหนี้ตามไปผูกใบของวันใหม่
    carry_pay_ids, carry_cn_ids = [], []
    if stale:
        carry = stale[0] if len(stale) == 1 and len(new_dates) == 1 else None
        if carry is not None:
            carry_pay_ids = list(carry.payments.values_list('id', flat=True))
            carry_cn_ids = list(carry.credit_notes.values_list('id', flat=True))
            if carry_cn_ids:
                CreditNote.objects.filter(id__in=carry_cn_ids).update(receipt=None)  # FK เป็น PROTECT
        protected = set() if carry is not None else set(
            CreditNote.objects.filter(receipt__in=stale).values_list('receipt_id', flat=True))
        if protected:
            SalesReceipt.objects.filter(id__in=protected).update(is_cancelled=True, cancelled_at=timezone.now())
        SalesReceipt.objects.filter(id__in=[r.id for r in stale if r.id not in protected]).delete()

    vat_p = sales_order.vat_percent or Decimal('0')
    for dt, batch_logs in by_date.items():
        receipt = existing.get(dt) or SalesReceipt(sales_order=sales_order, shipped_date=dt)
        subtotal = sum((log.shipment_value for log in batch_logs), Decimal('0'))
        vat_amount = (subtotal * vat_p / Decimal('100')).quantize(Decimal('0.01'))
        grand_total = subtotal + vat_amount

        old_due = receipt.due_date
        if receipt.pk is None or receipt.due_date is None:
            receipt.due_date = next(
                (log.payment_due_date for log in reversed(batch_logs) if log.payment_due_date),
                None,
            )

        # เขียนกลับเฉพาะตอนมีอะไรเปลี่ยนจริง — กัน UPDATE ซ้ำซ้อนตอน signal ยิงถี่ๆ (bulk ship)
        if (receipt.pk is None or receipt.subtotal != subtotal
                or receipt.vat_amount != vat_amount or receipt.grand_total != grand_total
                or receipt.due_date != old_due):
            receipt.subtotal = subtotal
            receipt.vat_amount = vat_amount
            receipt.grand_total = grand_total
            receipt.save()

        if dt in new_dates and (carry_pay_ids or carry_cn_ids):
            SalesPayment.objects.filter(id__in=carry_pay_ids).update(receipt=receipt)
            CreditNote.objects.filter(id__in=carry_cn_ids).update(receipt=receipt)


@receiver(post_save, sender=SalesDeliveryLog)
def _sync_receipt_on_delivery_save(sender, instance, raw=False, **kwargs):
    if raw:
        return
    sync_receipts_for_sales_order(instance.sales_order)


@receiver(post_delete, sender=SalesDeliveryLog)
def _sync_receipt_on_delivery_delete(sender, instance, **kwargs):
    try:
        so = instance.sales_order
    except SalesOrder.DoesNotExist:
        return
    if so and so.pk:
        sync_receipts_for_sales_order(so)


# 8. ระบบเอกสารสั่งผลิต
class ProductionOrder(models.Model):
    STATUS_CHOICES = [('Draft','ร่าง'),('Started','เริ่มผลิต'),('Finished','เสร็จบางส่วน'),('Completed','ปิดงาน/ครบถ้วน'),('Cancelled','ยกเลิก')]
    pd_number = models.CharField(max_length=50, unique=True, editable=False)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    quantity_planned = models.PositiveIntegerField(verbose_name="จำนวนที่วางแผน")
    quantity_actual = models.PositiveIntegerField(default=0, verbose_name="ผลิตได้สะสม")
    order_date = models.DateField(default=datetime.date.today,db_index=True)
    status = models.CharField(max_length=20, default='Draft', choices=STATUS_CHOICES)
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    bom = models.ForeignKey('BOM', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="สูตรที่ใช้ผลิต")
    barcode_obj = models.ForeignKey('ProductBarcode', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='production_orders', verbose_name="บาร์โค้ด")

    def clean(self):
        if self.product_id and not self.product.has_bom:
            raise ValidationError({'product': f"❌ สินค้า '{self.product}' ไม่ได้ติ๊ก มีBOM จึงสั่งผลิตไม่ได้"})
        if self.barcode_obj_id and self.product_id and self.barcode_obj.product_id != self.product_id:
            raise ValidationError({'barcode_obj': f"❌ บาร์โค้ด '{self.barcode_obj}' ไม่ใช่ของสินค้า '{self.product}' กรุณาเลือกใหม่"})
        # Validate 1: เช็กว่า BOM ที่เลือก เป็นของสินค้าตัวนี้จริงๆ
        if self.product_id and self.bom_id:
            if self.bom.product_id != self.product_id:
                raise ValidationError({
                    'bom': f"❌ BOM '{self.bom}' ไม่ใช่สูตรของสินค้า '{self.product}' กรุณาเลือกใหม่"
                })
            
    @property
    def quantity_pending_receipt(self):
        """สำหรับหน้า C1: ยอดที่ยังผลิตไม่ครบ (รอรับ)"""
        if self.status in ['Completed', 'Cancelled']:
            return 0
        return max(0, self.quantity_planned - self.quantity_actual)
    
    def generate_material_usage(self):
        """ก๊อปปี้รายการจาก BOM มาลงตารางใช้จริง"""
        if self.bom:
            # 🛑 1. ล้างของเก่าออกก่อน (เผื่อมีการกด Save ซ้ำเพื่ออัปเดตสูตร)
            self.material_usages.all().delete()
            
            # 🛑 2. เปลี่ยนจาก .items.all() เป็น .ingredients.all() ตามโค้ดเดิมของเปรม
            for ing in self.bom.ingredients.all():
                # สูตร: (ปริมาณใน BOM แปลงเป็นหน่วยหลักแล้ว) * (จำนวนที่วางแผนผลิต)
                total_needed = ing.quantity_base * self.quantity_planned
                
                ProductionMaterialUsage.objects.create(
                    production_order=self,
                    raw_material=ing.material, # ใช้ ing.material ตามโครงสร้าง BOM ของเปรม
                    planned_qty=total_needed,
                    actual_qty_to_use=total_needed
                )

    def save(self, *args, **kwargs):
        # 1. รันเลขที่ใบ PD
        if not self.pd_number: 
            self.pd_number = generate_number('PD', ProductionOrder, 'pd_number')
        
        # 2. Auto ดึง BOM ล่าสุดมาแปะถ้ายังไม่ได้เลือก
        if not self.bom and self.product:
            # ใบสั่งผลิตไม่ผูกลูกค้า -> สูตรทุกลูกค้า (ไม่หยิบสูตรเฉพาะลูกค้ามาใช้เอง)
            # มีบาร์โค้ด -> สูตรที่ชื่อตรงรหัสบาร์โค้ดก่อน (ไม่มีบาร์โค้ด = เหมือนเดิม: สูตรล่าสุดของสินค้า)
            self.bom = production_bom_for(self.product, self.barcode_obj)

        # 3. ตรรกะสถานะ (ของเปรม) — ติ๊ก "เริ่มผลิต" ที่ O5 แล้ว ไม่ใช่ร่าง แม้ยังไม่มียอดผลิตได้
        if self.status not in ['Completed', 'Cancelled']:
            started = bool(self.pk) and self.plan_slots.filter(started=True).exists()
            if self.quantity_actual <= 0:
                self.status = 'Started' if started else 'Draft'
            elif self.quantity_actual < self.quantity_planned:
                self.status = 'Started'
            elif self.quantity_actual >= self.quantity_planned:
                self.status = 'Finished'
        
        # ✅ บันทึกข้อมูลหลักก่อนเพื่อให้มี ID (Primary Key)
        super().save(*args, **kwargs)

        # 4. แตกรายการวัตถุดิบหลังจาก Save สำเร็จ (ต้องอยู่ภายใต้ฟังก์ชัน save)
        # เราเช็กว่ามี BOM และยังไม่มีรายการวัตถุดิบถูกสร้างมาก่อน (ป้องกันการสร้างซ้ำเวลาแก้ไขใบเดิม)
        if self.bom and not self.material_usages.exists():
            for ing in self.bom.ingredients.all():
                ProductionMaterialUsage.objects.create(
                    production_order=self,
                    raw_material=ing.material, # ใช้ .material ตามโครงสร้างสูตร
                    planned_qty=ing.quantity_base * self.quantity_planned,
                    actual_qty_to_use=ing.quantity_base * self.quantity_planned,
                    is_scrap=ing.is_scrap,
                )
    class Meta: verbose_name_plural = "O2. ใบสั่งผลิต (Productions)"


class ProductionLog(models.Model):
    production_order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='production_logs')
    quantity_finished = models.PositiveIntegerField(verbose_name="จำนวนที่เสร็จครั้งนี้")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    finished_date = models.DateTimeField(auto_now_add=True, verbose_name="วันเวลาที่เสร็จ")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name="ผู้บันทึก")
    # มาจากช่อง "ผลิตได้" ของการ์ดใน O5 (1 ช่องแผน = 1 แถวรับ) แก้ที่ไหนอีกฝั่งเห็นตาม — ว่าง = กรอกเองในใบ PD
    plan_slot = models.OneToOneField('ProductionPlanSlot', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='production_log', verbose_name="แผนงานผลิต (O5)")

    def _apply_stock(self, qty):
        """รับสินค้าสำเร็จรูปเข้า qty ชิ้น (ติดลบ = แก้จำนวนลง) + ตัดวัตถุดิบตามสัดส่วน + ยอดผลิตได้สะสม"""
        prod_order = self.production_order

        # 1. เพิ่มสต็อกสินค้าสำเร็จรูป (FG)
        prod_order.product.stock_quantity += qty
        prod_order.product.save()

        # 2. 🎯 ตัดสต็อกวัตถุดิบ/Package จาก "รายการที่จองไว้ในใบ PD" (ไม่ใช่จาก BOM กลาง)
        # วิธีนี้จะทำให้เปรมแก้จำนวนใช้จริงในหน้า PD ได้ และระบบจะตัดตามนั้น
        usage_ratio = Decimal(str(qty)) / Decimal(str(prod_order.quantity_planned))

        for usage in prod_order.material_usages.all():
            # คำนวณยอดตัดจาก 'จำนวนที่ระบุไว้ในใบสั่งผลิต'
            deduct_qty = usage.actual_qty_to_use * usage_ratio

            # หักสต็อกจริงของวัตถุดิบตัวนั้น
            usage.raw_material.stock_quantity -= deduct_qty
            usage.raw_material.save()

            # 🎯 วัตถุดิบที่ติ๊ก "เศษเสีย" ไว้ใน BOM — นอกจากตัดออกจากคลังหลักตามปกติแล้ว
            # ให้ย้าย (บวก) จำนวนที่ตัดไปนั้นเข้าคลังเศษเสียด้วย
            if usage.is_scrap:
                scrap_wh = Warehouse.objects.filter(type='scrap').first()
                if scrap_wh:
                    _warehouse_adjust(usage.raw_material, scrap_wh, int(deduct_qty))

            # ✅ บันทึกสะสมไว้ว่าตัดไปเท่าไหร่แล้ว เพื่อให้หน้า C1 คำนวณยอด "รอใช้" ได้แม่นยำ
            usage.used_so_far += deduct_qty
            usage.save()

        # 3. อัปเดตยอดสะสมในใบสั่งผลิต
        prod_order.quantity_actual += qty
        prod_order.save()

    def save(self, *args, **kwargs):
        if not self.pk:
            self._apply_stock(self.quantity_finished)
        else:
            # แก้จำนวนแถวเดิม (ใบ PD หรือช่อง "ผลิตได้" ใน O5) -> ปรับสต็อกเฉพาะส่วนต่าง
            old = ProductionLog.objects.filter(pk=self.pk).values_list('quantity_finished', flat=True).first()
            if old is not None and old != self.quantity_finished:
                self._apply_stock(self.quantity_finished - old)
        super().save(*args, **kwargs)

    # ✅ เพิ่มจุดที่ 2: ฟังก์ชันสำหรับจัดการตอน "ลบ" รายการผลิต
    def delete(self, *args, **kwargs):
        prod_order = self.production_order
        
        # 1. คืนสต็อกสินค้า (หักออก)
        prod_order.product.stock_quantity -= self.quantity_finished
        prod_order.product.save()

        # 2. คืนสต็อกวัตถุดิบ (บวกกลับเข้าสต็อก)
        bom = prod_order.bom or pick_bom(prod_order.product)
        if bom:
            for ing in bom.ingredients.all():
                return_qty = ing.quantity_base * self.quantity_finished
                ing.material.stock_quantity += return_qty
                ing.material.save()

                # 🎯 ตัวที่ตอนตัดสต็อกย้ายเข้าคลังเศษเสียไว้ด้วย ต้องคืน (หักออก) จากคลังเศษเสียด้วยเช่นกัน
                if ing.is_scrap:
                    scrap_wh = Warehouse.objects.filter(type='scrap').first()
                    if scrap_wh:
                        _warehouse_adjust(ing.material, scrap_wh, -int(return_qty))

        # 3. หักยอดผลิตสะสมคืน
        prod_order.quantity_actual -= self.quantity_finished
        prod_order.save()

        super().delete(*args, **kwargs)

class StockForecast(Product):
    class Meta:
        proxy = True
        verbose_name_plural = "F2. คาดการณ์ Stock"

class StockPlanning(Product):
    class Meta:
        proxy = True
        verbose_name_plural = "F1. ตารางการวางแผนสต็อก"

class FinanceReport(PurchaseOrder):
    class Meta:
        proxy = True
        verbose_name_plural = "A3. สรุปรายจ่าย (PO Report)"

class ShipmentPaymentReport(SalesDeliveryLog):
    class Meta:
        proxy = True
        verbose_name = "C4. สรุปรับชำระ (ตามการส่ง)"
        verbose_name_plural = "C4. สรุปรับชำระ (ตามการส่ง)"

# --- T2.1 รายการราคาสัญญาและค่าธรรมเนียม (Price List per Customer) ---
class CustomerProductContract(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, verbose_name="ลูกค้า")
    barcode = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ด")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")
    product_tag_link = models.ForeignKey(ProductTag, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="กลุ่มสินค้า (Tag)")
    contract_price = models.DecimalField(max_digits=10, decimal_places=4, verbose_name="ราคาสัญญา")
    dc_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name="ค่า DC (%)")
    rebate_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, verbose_name="Rebate (%)")

    def __str__(self):
        return f"{self.customer.company_name} - {self.product.name}"

    def clean(self):
        super().clean()
        if not self.barcode_id and not self.product_id:
            raise ValidationError({'barcode': 'กรุณาเลือกบาร์โค้ดเพื่อระบุสินค้า'})

    def save(self, *args, **kwargs):
        # product field เป็น readonly ในหน้า admin (ไม่ได้ส่งมากับฟอร์ม) ต้อง derive จาก barcode เองตรงนี้
        if self.barcode_id:
            self.product_id = self.barcode.product_id
        super().save(*args, **kwargs)

    def display_product_tags(self):
    # เช็คว่ามีสินค้า และสินค้ามีกลุ่ม (tags) หรือไม่
        if self.product and hasattr(self.product, 'tags'):
            tags = self.product.tags.all()
            if tags:
                # ดึงชื่อกลุ่มทั้งหมดมาต่อกันด้วย " , "
                return ", ".join([t.name for t in tags])
        return "-"
    
    display_product_tags.short_description = "กลุ่มสินค้า (Tag)"

    def validate_unique(self, exclude=None):
        """เตือนถ้า customer + barcode ซ้ำ ก่อนถึง DB constraint"""
        from django.core.exceptions import ValidationError
        if self.customer_id and self.barcode_id:
            qs = CustomerProductContract.objects.filter(
                customer_id=self.customer_id,
                barcode_id=self.barcode_id,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({
                    'barcode': f'ลูกค้านี้มีราคาสัญญาของบาร์โค้ดนี้อยู่แล้ว'
                })
        super().validate_unique(exclude=exclude)

    class Meta:
        verbose_name_plural = "S4. ราคาสัญญา&DC/Rebate"
        unique_together = ('customer', 'barcode')

_DUE_FIELDS = ('payment_term', 'payment_day', 'payment_day_2', 'billing_cycle', 'billing_ranges',
               'shift_weekend_to_monday')


def recompute_customer_due_dates(customer, today=None):
    """แก้เครดิต/วันกำหนดชำระของลูกค้า -> คำนวณวันครบกำหนดใหม่ให้ IV ที่ยังค้างและยังไม่ขายแฟคตอริ่ง
    (ใบ IV + วันกำหนดรับเงินของรายการส่งของในใบนั้น) — ใบที่รับเงินครบ/ปิดยอด/ขายแฟคตอริ่งแล้วไม่แตะ
    คืนจำนวนใบที่แก้"""
    from django.db.models.functions import TruncDate
    so_ids = list(SalesOrder.objects.filter(customer=customer, payment_status__in=('Unpaid', 'Partial'))
                  .values_list('id', flat=True))
    if not so_ids:
        return 0
    states = receipt_payment_states(so_ids, today)
    fx_rows = SalesPayment.objects.filter(order_id__in=so_ids).exclude(factoring_role='')
    factored_iv = set(fx_rows.exclude(receipt__isnull=True).values_list('receipt_id', flat=True))
    factored_so = set(fx_rows.filter(receipt__isnull=True).values_list('order_id', flat=True))
    changed = 0
    for r in SalesReceipt.objects.filter(pk__in=list(states)):
        state, left = states[r.pk][0], states[r.pk][1]
        if (state in ('PAID', 'SETTLED') or left <= 0 or r.pk in factored_iv
                or r.sales_order_id in factored_so):
            continue
        new_due = customer.compute_payment_due_date(r.shipped_date)
        if new_due == r.due_date:
            continue
        SalesReceipt.objects.filter(pk=r.pk).update(due_date=new_due)
        (SalesDeliveryLog.objects.filter(sales_order_id=r.sales_order_id, credit_note_item__isnull=True)
         .annotate(day=TruncDate('shipped_date')).filter(day=r.shipped_date).update(payment_due_date=new_due))
        changed += 1
    return changed


@receiver(models.signals.pre_save, sender=Customer)
def _customer_due_fields_before(sender, instance, **kwargs):
    instance._due_fields_old = (Customer.objects.filter(pk=instance.pk).values(*_DUE_FIELDS).first()
                                if instance.pk else None)


@receiver(post_save, sender=Customer)
def _customer_due_fields_after(sender, instance, created, **kwargs):
    old = getattr(instance, '_due_fields_old', None)
    instance._due_dates_recomputed = 0
    if created or not old:
        return
    if any(old[f] != getattr(instance, f) for f in _DUE_FIELDS):
        instance._due_dates_recomputed = recompute_customer_due_dates(instance)


@receiver(post_save, sender=CustomerProductContract)
@receiver(post_delete, sender=CustomerProductContract)
def recalc_product_price_on_contract_change(sender, instance, **kwargs):
    """เมื่อราคาสัญญา (CustomerProductContract) ถูกแก้ไข/ลบ ให้คำนวณ sale_price ของสินค้าที่เกี่ยวข้องใหม่"""
    instance.product.recalc_cost_and_price()

@receiver(post_save, sender=CustomerProductContract)
@receiver(post_delete, sender=CustomerProductContract)
def recalc_dc_rebate_on_contract_change(sender, instance, **kwargs):
    """เมื่อสัญญา (T2) ถูกแก้ไข/ลบ ให้คำนวณ dc_amount/rebate_amount ใหม่สำหรับใบส่งของ
    (SalesDeliveryLog/C6) ของ customer+product คู่นี้ — เฉพาะฝั่งที่ "ยังไม่ยืนยัน/ยังไม่จ่าย"
    เท่านั้น ฝั่งที่ confirm ไปแล้วถือเป็นยอดที่จ่ายจริงแล้ว ไม่แตะ

    หมายเหตุ: เดิม query หา contract ใหม่ทีละแถวใบส่งของ (N+1) แล้วยัง update ทีละแถวอีก —
    ลูกค้าที่มี T2 price contract เยอะ (เกิน ~100 รายการ) พอกด Save ฟอร์มทีเดียวจะทริกเกอร์
    signal นี้ซ้ำๆ ต่อ contract แต่ละแถว คูณกับ query ต่อแถวใบส่งของ กลายเป็น query รวมมหาศาล
    จน request ค้างเกิน timeout ของ gunicorn (WORKER TIMEOUT → error 500) — แก้โดย query หา
    contract แค่ครั้งเดียว แล้วอัปเดตใบส่งของทั้งหมดเป็นชุดเดียวด้วย bulk_update"""
    if kwargs.get('signal') is post_delete:
        contract = None
    else:
        contract = CustomerProductContract.objects.filter(
            customer_id=instance.customer_id,
            product_id=instance.product_id,
        ).first()

    logs = SalesDeliveryLog.objects.filter(
        sales_order__customer_id=instance.customer_id,
        product_id=instance.product_id,
    ).filter(
        models.Q(is_dc_confirmed=False) | models.Q(is_rebate_confirmed=False)
    )

    to_update = []
    for log in logs:
        old_dc, old_rebate = log.dc_amount, log.rebate_amount
        if contract:
            new_dc = log.shipment_value * (contract.dc_percent / 100)
            new_rebate = log.shipment_value * (contract.rebate_percent / 100)
        else:
            new_dc = Decimal('0')
            new_rebate = Decimal('0')
        if log.is_dc_confirmed:
            new_dc = old_dc
        if log.is_rebate_confirmed:
            new_rebate = old_rebate
        if new_dc != old_dc or new_rebate != old_rebate:
            log.dc_amount = new_dc
            log.rebate_amount = new_rebate
            to_update.append(log)

    if to_update:
        SalesDeliveryLog.objects.bulk_update(to_update, ['dc_amount', 'rebate_amount'])

# --- T2.2 ระบบปรับปรุงสต็อก (Stock Adjustment) ---
class StockAdjustment(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")
    adjustment_type = models.CharField(
        max_length=10, 
        choices=[('ADD', 'เพิ่มสต็อก (+)'), ('SUB', 'ลดสต็อก (-)')], 
        default='ADD'
    )
    quantity = models.IntegerField(verbose_name="จำนวนที่ปรับ")
    reason = models.CharField(max_length=255, verbose_name="หมายเหตุ/เหตุผล")
    adjustment_value = models.DecimalField(max_digits=12, decimal_places=2, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        # คำนวณมูลค่าตามราคาทุน (buy_price)
        self.adjustment_value = self.quantity * self.product.buy_price
        
        # ปรับปรุงยอดใน Product ทันที
        if self.adjustment_type == 'ADD':
            self.product.stock_quantity += self.quantity
        else:
            self.product.stock_quantity -= self.quantity
        
        self.product.save()
        super().save(*args, **kwargs)

    class Meta:
        verbose_name_plural = "W7. บันทึกการปรับสต็อก"

class SalesReport(Product): # ใช้ Product เป็นฐาน
    class Meta:
        proxy = True
        verbose_name = "F4. รายงานยอดขายตามสินค้า"
        verbose_name_plural = "F4. รายงานยอดขายตามสินค้า"

class PurchaseReport(Product): # รายงานยอดสั่งซื้อตามสินค้า (คู่กับ F4 ฝั่งซื้อ)
    class Meta:
        proxy = True
        verbose_name = "F5. รายงานยอดสั่งซื้อตามสินค้า"
        verbose_name_plural = "F5. รายงานยอดสั่งซื้อตามสินค้า"

# --- 5. Proxy Model สำหรับหน้า C6 (Shipment Accounting) ---
# --- ในไฟล์ models.py ---
# --- ในไฟล์ models.py ---
from decimal import Decimal # 👈 อย่าลืม import ไว้ด้านบนสุดของไฟล์นะครับ

class ShipmentAccounting(SalesDeliveryLog):
    class Meta:
        proxy = True
        verbose_name = "A5. การทำบัญชี DC/Rebate"
        verbose_name_plural = "A5. การทำบัญชี DC/Rebate"

    # ✅ เปลี่ยนชื่อเป็น calculate_revenue_total ตามที่ Admin เรียกหา
    def calculate_revenue_total(self):
        """
        คำนวณยอดรับเงินเต็ม (รวม VAT) โดยไม่หัก DC/Rebate
        ลำดับ VAT: SO -> Customer -> 0%
        """
        so = self.sales_order
        if not so:
            return Decimal('0')

        # ดึงค่า VAT
        vat_p = so.vat_percent if so.vat_percent is not None else (so.customer.vat if so.customer else Decimal('0'))
        
        # ยอดสินค้าก่อนภาษี (ใช้ค่าจาก shipment_value ที่เปรมบอกว่ามีอยู่แล้ว)
        base_revenue = self.shipment_value or Decimal('0')
        
        # คำนวณยอดรวมภาษี
        total = base_revenue * (Decimal('1') + (Decimal(str(vat_p)) / Decimal('100')))
        return total

    # 💡 ถ้าเปรมอยากเก็บชื่อเดิมไว้ใช้ที่อื่นด้วย ก็ทำ Alias ไว้แบบนี้ครับ
    def calculate_gross_revenue(self):
        return self.calculate_revenue_total()

class ProductionMaterialUsage(models.Model):
    """รายการวัตถุดิบที่ "จอง" ไว้สำหรับใบสั่งผลิตนี้"""
    production_order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='material_usages')
    raw_material = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="วัตถุดิบ/Package")
    planned_qty = models.DecimalField(max_digits=12, decimal_places=4, default=0, verbose_name="จำนวนตามสูตร (Total)")
    actual_qty_to_use = models.DecimalField(max_digits=12, decimal_places=4, verbose_name="จำนวนที่ต้องใช้จริง (ปรับแต่งได้)")
    used_so_far = models.DecimalField(max_digits=12, decimal_places=4, default=0, verbose_name="ตัดสต็อกไปแล้ว")
    auto_produce = models.BooleanField(default=False, verbose_name="ผลิตทันที (Auto PD)")
    is_produced = models.BooleanField(default=False, editable=False)
    is_scrap = models.BooleanField(
        default=False,
        editable=False,
        verbose_name="เศษเสีย",
        help_text="คัดลอกมาจาก BOMIngredient.is_scrap ตอนสร้างใบสั่งผลิต",
    )

    @property
    def pending_use(self):
        """สำหรับหน้า C1: ยอดรอใช้ (ที่ยังไม่ถูกตัดสต็อก)"""
        if self.production_order.status in ['Completed', 'Cancelled']:
            return 0
        return max(0, self.actual_qty_to_use - self.used_so_far)
    def load_materials_from_bom(self):
        if not self.bom:
            return

        from .models import ProductionMaterialUsage
        
        # 1. ดึงรายการจาก BOM มาสร้างรายการจองวัตถุดิบ
        for item in self.bom.items.all():
            # สูตร: (จำนวนต่อหน่วย) * (จำนวนที่แผนจะผลิต)
            total_needed = item.quantity * self.quantity_planned
            
            ProductionMaterialUsage.objects.create(
                production_order=self,
                raw_material=item.raw_material,
                planned_qty=total_needed,      # จำนวนตามสูตร
                actual_qty_to_use=total_needed, # ยอดที่ต้องใช้จริง (เริ่มต้นให้เท่ากัน)
                used_so_far=0                  # เริ่มต้นยังไม่ตัดสต็อก
            )

class AdvanceOrderRule(models.Model):
    """กฎการสั่งซื้อ/สั่งผลิตล่วงหน้าแบบซ้ำ (ทุก N วัน จนถึงวันสิ้นสุด)"""
    ORDER_TYPE_CHOICES = [('PURCHASE', 'ใบสั่งซื้อ'), ('PRODUCTION', 'ใบสั่งผลิต')]

    fo_number = models.CharField(max_length=50, unique=True, editable=False)
    order_type = models.CharField(max_length=10, choices=ORDER_TYPE_CHOICES, default='PURCHASE', verbose_name="ประเภท")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")

    # --- เฉพาะ PRODUCTION ---
    barcode_obj = models.ForeignKey('ProductBarcode', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="บาร์โค้ดที่จะผลิต")
    bom = models.ForeignKey('BOM', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="สูตรที่ใช้ผลิต")

    # --- เฉพาะ PURCHASE ---
    supplier = models.ForeignKey('Supplier', null=True, blank=True, on_delete=models.SET_NULL, verbose_name="ผู้จำหน่าย")

    quantity = models.PositiveIntegerField(verbose_name="จำนวนต่อครั้ง")
    frequency_days = models.PositiveIntegerField(verbose_name="ความถี่ (ทุกกี่วัน)")
    end_date = models.DateField(null=True, blank=True, verbose_name="วันสิ้นสุด")
    next_run_date = models.DateField(default=datetime.date.today, verbose_name="รอบถัดไป")

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.order_type == 'PURCHASE' and not self.supplier_id:
            raise ValidationError({'supplier': "❌ ใบสั่งซื้อล่วงหน้าต้องเลือกผู้จำหน่ายก่อน"})
        if self.order_type == 'PRODUCTION' and self.product_id and not self.product.has_bom:
            raise ValidationError({'product': f"❌ สินค้า '{self.product}' ไม่ได้ติ๊ก มีBOM จึงสั่งผลิตไม่ได้"})
        if self.order_type == 'PRODUCTION' and not self.bom_id:
            raise ValidationError({'bom': "❌ ใบสั่งผลิตล่วงหน้าต้องเลือกสูตรการผลิต (BOM) ก่อน"})
        if self.barcode_obj_id and self.product_id and self.barcode_obj.product_id != self.product_id:
            raise ValidationError({'barcode_obj': f"❌ บาร์โค้ด '{self.barcode_obj}' ไม่ใช่ของสินค้า '{self.product}' กรุณาเลือกใหม่"})

    def save(self, *args, **kwargs):
        if not self.fo_number:
            self.fo_number = generate_number('FO', AdvanceOrderRule, 'fo_number')
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.fo_number} - {self.get_order_type_display()} - {self.product} (ทุก {self.frequency_days} วัน)"

    class Meta:
        verbose_name_plural = "F3. ใบสั่งผลิต/ใบสั่งซื้อล่วงหน้า"


def run_due_advance_orders():
    """สร้างใบสั่งซื้อ/ใบสั่งผลิตจริงจากกฎที่ถึงรอบแล้ว — เรียกจาก AdvanceOrderRunnerMiddleware"""
    today = datetime.date.today()
    due_rules = AdvanceOrderRule.objects.filter(next_run_date__lte=today).exclude(
        end_date__isnull=False, end_date__lt=today
    )
    for rule in due_rules:
        new_next_run = today + datetime.timedelta(days=rule.frequency_days)
        # compare-and-swap: ชนะ race แล้วค่อยสร้างเอกสารจริง กัน request คู่ขนานสร้างซ้ำ
        won = AdvanceOrderRule.objects.filter(pk=rule.pk, next_run_date=rule.next_run_date).update(next_run_date=new_next_run)
        if not won:
            continue

        if rule.order_type == 'PURCHASE':
            po = PurchaseOrder.objects.create(supplier=rule.supplier)
            PurchaseItem.objects.create(purchase_order=po, product=rule.product, quantity_unit=rule.quantity, unit_price=0)
        else:
            ProductionOrder.objects.create(product=rule.product, bom=rule.bom, quantity_planned=rule.quantity)

class InternationalPurchaseTracking(PurchaseOrder):
    class Meta:
        proxy = True
        verbose_name = "P4. ติดตามสินค้าต่างประเทศ"
        verbose_name_plural = "P4. ติดตามสินค้าต่างประเทศ"

class SalesContract(models.Model):
    customer = models.ForeignKey('Customer', on_delete=models.CASCADE, verbose_name="ลูกค้า")
    contract_name = models.CharField(max_length=255, verbose_name="ชื่อสัญญา/เลขที่สัญญา")
    start_date = models.DateField(verbose_name="วันที่เริ่มสัญญา")
    end_date = models.DateField(verbose_name="วันที่สิ้นสุดสัญญา")
    is_active = models.BooleanField(default=True, verbose_name="สถานะใช้งาน")

    # วันครบกำหนดจ่ายของใบสรุป A6 = "จ่ายวันที่" ของเดือนที่รอบการคำนวณ (ในเงื่อนไข) จบ หรือเดือนถัดไป
    # — ไม่มีผลกับยอดเงิน (ยอด/ช่วงของใบ ตามรอบการคำนวณของแต่ละเงื่อนไข) ดู _contract_payout_date
    PAYOUT_DELAY = [
        ('SAME_PERIOD', 'เดือนเดียวกับที่จบรอบ'),
        ('NEXT_PERIOD', 'เดือนถัดไป'),
    ]

    payout_delay = models.CharField(max_length=30, choices=PAYOUT_DELAY, default='NEXT_PERIOD', verbose_name="จ่ายเดือน",
                                    help_text="นับจากเดือนที่รอบการคำนวณของเงื่อนไขจบ (ต่อใบส่งของ = เดือนที่รับเงินครบ)")
    payout_day = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(31)],
                                                  verbose_name="จ่ายวันที่ (1-31)",
                                                  help_text="เดือนที่มีไม่ถึงวันนี้ = วันสุดท้ายของเดือน")

    def __str__(self):
        return f"{self.contract_name} - {self.customer.company_name}"

    class Meta:
        verbose_name = "A7. สัญญาการขาย"
        verbose_name_plural = "A7. สัญญาการขาย"

class ContractCondition(models.Model):
    TYPE_CHOICES = [
        ('TOTAL_SALES', '1. คำนวณจากยอดขายรวม'),
        ('PRODUCT_BASED', '2. คำนวณตามสินค้า/กลุ่มสินค้า'),
    ]
    PERIOD_CHOICES = [
        ('PER_DELIVERY', 'ต่อใบส่งของ'),
        ('MONTHLY', 'รายเดือน'),
        ('QUARTERLY', 'รายไตรมาส'),
        ('YEARLY', 'รายปี'),
        ('YTD', 'ยอดรวมถึงปัจจุบัน (YTD)'),
    ]
    CALC_METHOD = [
        ('PERCENT_SALES', '% จากยอดขาย'),
        ('AMOUNT_PER_QTY', 'บาทต่อจำนวนชิ้น (เฉพาะแบบที่ 2)'),
    ]

    contract = models.ForeignKey(SalesContract, on_delete=models.CASCADE, related_name='conditions')
    # มี default = ตัวเลือกแรก (dropdown ไม่มีช่องว่าง browser เลือกตัวแรกให้) — ไม่งั้นแถวว่างที่ admin เพิ่มให้
    # ถูกนับว่า "กรอกแล้ว" แล้วติด required ที่ช่องค่า บันทึกสัญญาไม่ได้จนกว่าจะลบแถว (A8 ตั้ง default ไว้แล้ว)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='TOTAL_SALES', verbose_name="ประเภทเงื่อนไข")
    period = models.CharField(max_length=20, choices=PERIOD_CHOICES, default='PER_DELIVERY', verbose_name="รอบการคำนวณ")
    
    # เจาะจงสินค้า (ใช้สำหรับแบบที่ 2)
    product = models.ForeignKey('Product', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="สินค้าเฉพาะเจาะจง")
    product_tag_link = models.ForeignKey(ProductTag, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="กลุ่มสินค้า (Tag)")
    
    # วิธีคำนวณและค่าที่ได้
    method = models.CharField(max_length=20, choices=CALC_METHOD, default='PERCENT_SALES', verbose_name="วิธีคำนวณ")
    value = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="ค่าที่ระบุ (% หรือ บาท)")

    def clean(self):
        # ตามสินค้า/กลุ่ม แต่ไม่ได้เลือกทั้งคู่ = ไม่มีวันมียอด -> เตือนตอนบันทึก
        if self.type == 'PRODUCT_BASED' and not self.product_id and not self.product_tag_link_id:
            raise ValidationError("เงื่อนไขตามสินค้า/กลุ่มสินค้า ต้องเลือกสินค้าหรือกลุ่มสินค้า (Tag)")

    def delivery_rebate(self, delivery):
        """Rebate ของรายการส่งของ 1 แถวตามเงื่อนไขนี้ (แถวลดหนี้ติดลบ = ลดยอด)"""
        if self.method == 'PERCENT_SALES':
            return round_money((delivery.shipment_value or 0) * self.value / Decimal(100))
        return round_money(Decimal(delivery.quantity_shipped or 0) * self.value)

    class Meta:
        verbose_name = "เงื่อนไขสัญญา"
        verbose_name_plural = "เงื่อนไขสัญญา"

class PayoutCategory(models.Model):
    """ประเภทสัญญาของรายการที่สร้างเองใน A6 (ส่งเสริมการขาย / สินค้าใหม่ / อื่นๆ) — เพิ่ม/แก้ชื่อ/ลบได้จากช่องเลือก"""
    name = models.CharField(max_length=100, unique=True, verbose_name="ประเภทสัญญา",
                            error_messages={'unique': "มีประเภทนี้อยู่แล้ว"})

    class Meta:
        ordering = ['id']
        verbose_name = "ประเภทสัญญา (A6)"
        verbose_name_plural = "ประเภทสัญญา (A6)"

    def __str__(self):
        return self.name


class RebatePayout(models.Model):
    """A6. รายการสัญญาซื้อ/ขาย — 1 ใบ = ยอดที่ต้องจ่ายตามสัญญา 1 รอบ (เงินออกทั้งสองฝั่ง เป็นรายการจ่ายแยก ไม่หัก/เพิ่มใน SO/PO)
    ขาย (contract): Rebate ตามสัญญาขาย | ซื้อ (purchase_contract): ค่าคอมฯ ตามสัญญาซื้อ"""
    contract = models.ForeignKey(SalesContract, on_delete=models.CASCADE, null=True, blank=True,
                                 verbose_name="สัญญาการขาย")
    purchase_contract = models.ForeignKey('PurchaseContract', on_delete=models.CASCADE, null=True, blank=True,
                                          related_name='payouts', verbose_name="สัญญาการซื้อ")
    # เงื่อนไขที่ใช้คำนวณใบนี้ — 1 ใบ = 1 เงื่อนไข (หลายเงื่อนไขในสัญญาเดียว = ค่าคอมฯ บวกกัน แยกใบ)
    sales_condition = models.ForeignKey('ContractCondition', on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='payouts', editable=False)
    purchase_condition = models.ForeignKey('PurchaseContractCondition', on_delete=models.SET_NULL, null=True,
                                           blank=True, related_name='payouts', editable=False)
    # รอบ "ต่อคำสั่งซื้อ" = 1 ใบสั่งซื้อต่อ 1 ใบสรุป
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+', editable=False, verbose_name="ใบสั่งซื้อ")
    # รอบ "ต่อใบส่งของ" (ฝั่งขาย) = 1 ใบ IV ต่อ 1 ใบสรุป
    sales_receipt = models.ForeignKey('SalesReceipt', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+', editable=False, verbose_name="ใบส่งของ")
    period_start =models.DateField(verbose_name="ยอดสะสมตั้งแต่วันที่")
    period_end = models.DateField(verbose_name="ยอดสะสมถึงวันที่")
    payout_date = models.DateField(verbose_name="กำหนดวันที่ต้องจ่าย")
    
    total_sales_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                             verbose_name="ยอดซื้อ/ขายในรอบ (ก่อน VAT)")
    rebate_amount = models.DecimalField(max_digits=18, decimal_places=4, verbose_name="ค่าคอมฯ/Rebate")
    # รายการที่สร้างเองใน A6 (ไม่ได้มาจากสัญญา A7/A8): ชื่อรายการ + ลูกค้า (ผูกบัญชี/รอบรับชำระ) + ประเภทสัญญา
    title = models.CharField(max_length=255, blank=True, default='', verbose_name="ชื่อรายการ")
    customer = models.ForeignKey('Customer', on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='manual_payouts', verbose_name="ลูกค้า")
    category = models.ForeignKey(PayoutCategory, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='payouts', verbose_name="ประเภทสัญญา")
    # ฝั่งซื้อเลือกได้ว่าคิดค่าคอมฯ เป็นบาท หรือสกุลของใบสั่งซื้อ — ฝั่งขายเป็นบาทเสมอ
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='THB', verbose_name="สกุลเงิน")

    # จ่ายเป็นงวด (RebatePayoutPayment): สถานะคำนวณจากยอดงวดรวม (refresh_status) — ไม่ได้ตั้งเอง
    STATUS_CHOICES = [('PENDING', 'รอจ่าย'), ('PARTIAL', 'จ่ายบางส่วน'), ('PAID', 'จ่ายแล้ว')]
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', editable=False)
    ref_invoice = models.CharField(max_length=100, blank=True, verbose_name="เลขที่ใบลดหนี้/ใบจ่ายเงิน")

    @property
    def is_purchase(self):
        return bool(self.purchase_contract_id)

    @property
    def is_manual(self):
        return not self.contract_id and not self.purchase_contract_id

    @property
    def sales_customer(self):
        """ลูกค้าฝั่งขาย (สัญญาขาย หรือรายการที่สร้างเอง) — None = สัญญาซื้อ"""
        if self.contract_id:
            return self.contract.customer
        return self.customer if self.customer_id else None

    @property
    def display_name(self):
        if self.contract_id:
            return self.contract.contract_name
        if self.purchase_contract_id:
            return self.purchase_contract.contract_name
        return self.title or '-'

    @property
    def party_name(self):
        if self.purchase_contract_id:
            return self.purchase_contract.supplier.company_name
        customer = self.sales_customer
        return customer.company_name if customer else '-'

    @property
    def period_label(self):
        if self.is_manual or not self.period_start:
            return ''
        return f"({self.period_start:%d/%m/%Y}–{self.period_end:%d/%m/%Y})"

    @property
    def paid_total(self):
        """ยอดที่จ่าย/หักไปแล้วรวมทุกงวด (สกุลของใบ)"""
        return self.installments.aggregate(t=Sum('amount'))['t'] or Decimal(0)

    @property
    def outstanding(self):
        return max(round_money((self.rebate_amount or 0) - self.paid_total), Decimal(0))

    def refresh_status(self):
        """สถานะตามยอดงวดรวม: ยังไม่มีงวด = รอจ่าย, ไม่ครบ = จ่ายบางส่วน, ครบ = จ่ายแล้ว (update ไม่ยิง signal)"""
        paid = round_money(self.paid_total)
        total = round_money(self.rebate_amount or 0)
        status = 'PENDING' if paid <= 0 else ('PAID' if paid >= total else 'PARTIAL')
        if status != self.status:
            RebatePayout.objects.filter(pk=self.pk).update(status=status)
            self.status = status
        return status

    def recalculate_totals(self):
        """คำนวณยอดรวมใหม่จากรายการในใบ (ขาย: รายการส่งของ | ซื้อ: รายการจ่ายเงินค่าสินค้า)"""
        from django.db.models import Sum
        items = self.purchase_items if self.purchase_contract_id else self.items
        totals = items.aggregate(total_sales=Sum('base_amount'), total_rebate=Sum('commission_amount'))
        RebatePayout.objects.filter(pk=self.pk).update(
            total_sales_amount=totals['total_sales'] or 0,
            rebate_amount=totals['total_rebate'] or 0,
        )
        # ยอดใบเปลี่ยน -> สถานะ (จ่ายครบ/บางส่วน) เทียบกับงวดที่จ่ายไปแล้วใหม่
        RebatePayout.objects.get(pk=self.pk).refresh_status()

    def __str__(self):
        return f"{self.contract or self.purchase_contract} | {self.period_start} – {self.period_end}"

    class Meta:
        verbose_name = "รายการสัญญาซื้อ/ขาย"
        verbose_name_plural = "A6. รายการสัญญาซื้อ/ขาย"


class RebatePayoutPayment(models.Model):
    """A6 งวดจ่ายของใบสรุป — 1 ใบจ่ายได้หลายงวดจนครบยอด แต่ละงวดเลือกวิธีเอง
    SEPARATE = จ่ายแยก (โอนออกจากสมุดบัญชี) | DEDUCT = หักจากเงินลูกค้าในเดือนที่เลือก (สัญญาขายเท่านั้น)
    สมุดบัญชี 1 รายการต่องวด (หัก = "Sale Contract" แยกจากก้อน DC/Rebate ของ A5, สร้างใน resync_factoring_month)"""
    METHOD_CHOICES = [('SEPARATE', 'ทั่วไป (จ่ายจากบัญชี)'), ('DEDUCT', 'ตามกำหนดชำระ (หักจากยอดรับชำระ)')]
    payout = models.ForeignKey(RebatePayout, on_delete=models.CASCADE, related_name='installments',
                               verbose_name="ใบสรุป")
    method = models.CharField(max_length=10, choices=METHOD_CHOICES, default='SEPARATE', verbose_name="วิธีจ่าย")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))],
                                 verbose_name="ยอดงวดนี้")
    paid_date = models.DateField(null=True, blank=True, verbose_name="วันที่จ่าย", help_text="จ่ายแยก")
    paid_time = models.TimeField(null=True, blank=True, verbose_name="เวลาที่จ่าย", help_text="ชำระทั่วไป")
    bank_account = models.ForeignKey('BankAccount', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+', verbose_name="จ่ายจากสมุดบัญชี", help_text="จ่ายแยก")
    deduct_month = models.DateField(null=True, blank=True, verbose_name="หักรอบเดือน", help_text="หักจากเงินลูกค้า")
    exchange_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True,
                                        validators=[MinValueValidator(Decimal('0.0001'))], verbose_name="ExRate ตอนจ่าย",
                                        help_text="สกุลต่างประเทศ: บาทต่อ 1 หน่วยเงิน")
    ref = models.CharField(max_length=100, blank=True, verbose_name="เลขที่เอกสาร")
    # ชำระทั่วไปหลายรายการพร้อมกัน (action A6) = 1 รายการเดินบัญชีต่อ (สมุดบัญชี, วันที่) — rebuild_payment_batch
    batch_ref = models.CharField(max_length=32, blank=True, default='', db_index=True, editable=False)

    class Meta:
        ordering = ['id']
        verbose_name = "งวดจ่าย"
        verbose_name_plural = "งวดจ่าย / หัก"

    def __str__(self):
        return f"{self.get_method_display()} {self.amount:,.2f}"

    @property
    def amount_thb(self):
        rate = self.exchange_rate if self.payout.currency != 'THB' and self.exchange_rate else Decimal(1)
        return round_money((self.amount or 0) * rate)

    def clean(self):
        payout = self.payout if self.payout_id else None
        if payout is None:
            return
        if self.method == 'DEDUCT':
            if payout.sales_customer is None:
                raise ValidationError({'method': "ชำระตามกำหนดได้เฉพาะรายการที่มีลูกค้า (สัญญาขาย/รายการที่สร้างเอง)"})
            if not self.deduct_month:
                raise ValidationError({'deduct_month': "เลือกรอบเดือนที่จะหัก"})
        elif payout.currency != 'THB' and not self.exchange_rate:
            raise ValidationError({'exchange_rate': f"กรอก ExRate ตอนจ่าย ({payout.currency})"})
        if getattr(self, '_total_checked_by_formset', False):
            return  # หน้าใบ: formset เช็คยอดรวมทุกแถวเอง (แก้หลายงวดพร้อมกันได้)
        others = payout.installments.exclude(pk=self.pk).aggregate(t=Sum('amount'))['t'] or Decimal(0)
        if self.amount and others + self.amount > round_money(payout.rebate_amount or 0):
            raise ValidationError({'amount': f"เกินยอดคงค้าง (คงค้าง {round_money(payout.rebate_amount or 0) - others:,.2f})"})


class RebatePayoutItem(models.Model):
    """รายการส่งสินค้าที่นับในรอบการคำนวณ Rebate นี้"""
    payout = models.ForeignKey(
        RebatePayout, on_delete=models.CASCADE,
        related_name='items', verbose_name="ใบสรุป Rebate"
    )
    delivery = models.ForeignKey(
        SalesDeliveryLog, on_delete=models.PROTECT,
        related_name='payout_items', verbose_name="รายการส่งของ"
    )
    shipped_date = models.DateTimeField(verbose_name="วันที่ส่งของ")
    # เงื่อนไขที่ใช้คิดแถวนี้ — 1 ใบสรุป (1 ครั้งที่กดยืนยัน) อาจมีหลายเงื่อนไข; ว่าง = ใบเก่า ใช้เงื่อนไขของใบ
    condition = models.ForeignKey('ContractCondition', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='payout_items', editable=False)
    # ยอดตามเงื่อนไขสัญญา (A7) ตอนคำนวณ — ไม่เปลี่ยนตามรายการส่งของที่แก้ทีหลัง
    base_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name="ยอดขาย (ก่อน VAT)")
    commission_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name="Rebate")

    def save(self, *args, **kwargs):
        # ซิงค์วันที่กลับไปที่ SalesDeliveryLog จริง
        SalesDeliveryLog.objects.filter(pk=self.delivery_id).update(shipped_date=self.shipped_date)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.delivery.product} | {self.shipped_date:%d/%m/%Y}"

    class Meta:
        ordering = ['shipped_date']
        verbose_name = "รายการส่งของในรอบ Rebate"


@receiver(post_save, sender=RebatePayoutItem)
@receiver(post_delete, sender=RebatePayoutItem)
def recalc_payout_on_item_change(sender, instance, **kwargs):
    """เมื่อ item เปลี่ยน (เพิ่ม/แก้/ลบ) ให้คำนวณยอดรวมใน RebatePayout ใหม่"""
    try:
        instance.payout.recalculate_totals()
    except RebatePayout.DoesNotExist:
        pass


# ============================================================
# A8. สัญญาการซื้อ (ค่าคอมมิชชั่นฝั่งซื้อ — เราเป็นผู้จ่าย) — โครงเดียวกับ A7
# คิดจากยอดที่จ่ายเงินจริง (ประวัติการจ่ายเงินใน A3) เฉพาะรายการที่ติ๊ก "สินค้า" — ยอดก่อน VAT — เมื่อใบสั่งซื้อจ่ายครบแล้ว
# action "คำนวณค่าคอมฯ" -> สร้างใบสรุปใน A6 (รายการสัญญาซื้อ/ขาย) แยกตามรอบ
# ============================================================
class PurchaseContract(models.Model):
    supplier = models.ForeignKey('Supplier', on_delete=models.CASCADE, verbose_name="ผู้จำหน่าย")
    contract_name = models.CharField(max_length=255, verbose_name="ชื่อสัญญา/เลขที่สัญญา")
    start_date = models.DateField(verbose_name="วันที่เริ่มสัญญา")
    end_date = models.DateField(verbose_name="วันที่สิ้นสุดสัญญา")
    is_active = models.BooleanField(default=True, verbose_name="สถานะใช้งาน")

    payout_delay = models.CharField(max_length=30, choices=SalesContract.PAYOUT_DELAY, default='NEXT_PERIOD',
                                    verbose_name="จ่ายเดือน",
                                    help_text="นับจากเดือนที่รอบการคำนวณของเงื่อนไขจบ (ต่อคำสั่งซื้อ = เดือนที่จ่ายเงินครบ)")
    payout_day = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(31)],
                                                  verbose_name="จ่ายวันที่ (1-31)",
                                                  help_text="เดือนที่มีไม่ถึงวันนี้ = วันสุดท้ายของเดือน")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")

    def __str__(self):
        return f"{self.contract_name} - {self.supplier.company_name}"

    def product_payments(self, any_supplier=False):
        """รายการจ่ายค่าสินค้า (ติ๊ก 'สินค้า') ในช่วงสัญญา — ไม่นับใบสั่งซื้อที่ยกเลิก
        any_supplier: เงื่อนไขตามสินค้า/กลุ่มสินค้า นับใบสั่งซื้อของผู้จำหน่ายทุกราย
        (ผู้จำหน่ายในสัญญาอาจเป็นนายหน้าที่รับค่าคอมฯ ไม่ใช่ผู้ขายของ) — ยอดซื้อรวมนับเฉพาะผู้จำหน่ายในสัญญา"""
        qs = PurchasePaymentLog.objects.filter(is_product=True, payment_date__gte=self.start_date,
                                               payment_date__lte=self.end_date)
        if not any_supplier:
            qs = qs.filter(purchase_order__supplier_id=self.supplier_id)
        return qs.exclude(purchase_order__status='Cancelled').select_related('purchase_order')

    class Meta:
        verbose_name = "A8. สัญญาการซื้อ"
        verbose_name_plural = "A8. สัญญาการซื้อ"


class PurchaseContractCondition(models.Model):
    TYPE_CHOICES = [
        ('TOTAL_PURCHASE', '1. คำนวณจากยอดซื้อรวม'),
        ('PRODUCT_BASED', '2. คำนวณตามสินค้า/กลุ่มสินค้า'),
    ]
    PERIOD_CHOICES = [
        ('PER_ORDER', 'ต่อคำสั่งซื้อ'),
        ('MONTHLY', 'รายเดือน'),
        ('QUARTERLY', 'รายไตรมาส'),
        ('YEARLY', 'รายปี'),
        ('YTD', 'ยอดรวมถึงปัจจุบัน (YTD)'),
    ]
    CALC_METHOD = [
        ('PERCENT', '% จากยอดซื้อ'),
        ('AMOUNT_PER_QTY', 'ต่อจำนวนชิ้น'),
    ]
    CURRENCY_BASIS = [
        ('THB', 'บาท'),
        ('ORDER', 'ตามใบสั่งซื้อ'),
    ]

    contract = models.ForeignKey(PurchaseContract, on_delete=models.CASCADE, related_name='conditions')
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='TOTAL_PURCHASE', verbose_name="ประเภทเงื่อนไข")
    period = models.CharField(max_length=20, choices=PERIOD_CHOICES, default='PER_ORDER', verbose_name="รอบการคำนวณ")
    product = models.ForeignKey('Product', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="สินค้าเฉพาะเจาะจง")
    product_tag_link = models.ForeignKey(ProductTag, on_delete=models.SET_NULL, null=True, blank=True,
                                         verbose_name="กลุ่มสินค้า (Tag)")
    method = models.CharField(max_length=20, choices=CALC_METHOD, default='PERCENT', verbose_name="วิธีคำนวณ")
    value = models.DecimalField(max_digits=10, decimal_places=4, verbose_name="ค่าที่ระบุ (% หรือ ต่อชิ้น)")
    # บาท = แปลงยอดจ่ายเป็นบาทด้วย ExRate ตอนจ่าย | ตามใบสั่งซื้อ = คิดเป็นสกุลของใบสั่งซื้อ (ค่าคอมฯ ได้เป็นสกุลนั้น)
    currency = models.CharField(max_length=5, choices=CURRENCY_BASIS, default='THB', verbose_name="สกุลเงิน")

    def clean(self):
        if self.type == 'PRODUCT_BASED' and not self.product_id and not self.product_tag_link_id:
            raise ValidationError("เงื่อนไขตามสินค้า/กลุ่มสินค้า ต้องเลือกสินค้าหรือกลุ่มสินค้า (Tag)")

    class Meta:
        verbose_name = "เงื่อนไขสัญญา"
        verbose_name_plural = "เงื่อนไขสัญญา (คิดจากยอดจ่ายค่าสินค้า ก่อน VAT — เฉพาะรายการที่ติ๊ก 'สินค้า' ใน A3)"

    def matches(self, product):
        if self.type != 'PRODUCT_BASED':
            return True
        if self.product_id:
            return product.pk == self.product_id
        if self.product_tag_link_id:
            return product.tags.filter(pk=self.product_tag_link_id).exists()
        return False

    def payment_lines(self, log):
        """แตกยอดจ่าย 1 รายการเป็นรายสินค้าตามสัดส่วนมูลค่าในใบสั่งซื้อ (ยอดก่อน VAT)
        -> (สกุล, [{'product', 'qty', 'base', 'percent', 'commission'}]) เฉพาะสินค้าที่เข้าเงื่อนไข"""
        po = log.purchase_order
        currency = po.currency if self.currency == 'ORDER' else 'THB'
        rate = Decimal(1) if currency == po.currency else (log.exchange_rate or po.exchange_rate or Decimal(1))
        items = [i for i in po.items.select_related('product') if i.total_price]
        items_total = sum((Decimal(i.total_price) for i in items), Decimal(0))
        if not items_total:
            return currency, []
        vat = po.vat_percent or Decimal(0)
        paid_before_vat = (log.amount or 0) * Decimal(100) / (Decimal(100) + vat)
        ratio = paid_before_vat / items_total  # สัดส่วนของใบที่จ่ายรอบนี้
        lines = []
        for item in items:
            if not self.matches(item.product):
                continue
            base = Decimal(item.total_price) * ratio * rate
            qty = Decimal(item.quantity_ordered) * ratio
            if self.method == 'PERCENT':
                commission = base * self.value / Decimal(100)
                percent = self.value
            else:
                commission = qty * self.value
                percent = (commission / base * 100) if base else Decimal(0)
            lines.append({'product': item.product, 'qty': qty.quantize(Decimal('0.01')), 'base': round_money(base),
                          'percent': percent.quantize(Decimal('0.01')), 'commission': round_money(commission)})
        return currency, lines


class PurchaseCommissionItem(models.Model):
    """รายการจ่ายเงินค่าสินค้าที่นับในใบสรุปค่าคอมฯ (A6 ฝั่งซื้อ) — เก็บยอดตอนคำนวณไว้ ไม่เปลี่ยนตามใบสั่งซื้อที่แก้ทีหลัง"""
    payout = models.ForeignKey(RebatePayout, on_delete=models.CASCADE, related_name='purchase_items',
                               verbose_name="ใบสรุป")
    payment = models.ForeignKey(PurchasePaymentLog, on_delete=models.PROTECT, related_name='commission_items',
                                verbose_name="รายการจ่ายเงิน")
    base_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name="ยอดซื้อ (ก่อน VAT)")
    commission_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name="ค่าคอมฯ")

    class Meta:
        ordering = ['payment__payment_date', 'id']
        verbose_name = "รายการจ่ายเงินในรอบค่าคอมฯ"


def _contract_payout_date(contract, period_end):
    """วันครบกำหนดจ่ายของรอบที่จบวันที่ period_end (ทุกรอบการคำนวณ: ต่อใบ/เดือน/ไตรมาส/ปี)
    = "จ่ายวันที่" ของเดือนที่จบรอบ หรือเดือนถัดไป ตามที่ตั้งในสัญญา"""
    import calendar
    y, m = period_end.year, period_end.month
    if contract.payout_delay == 'NEXT_PERIOD':
        y, m = y + m // 12, m % 12 + 1
    return datetime.date(y, m, min(contract.payout_day, calendar.monthrange(y, m)[1]))


def _contract_period(period, d):
    """รอบของวันที่ d -> (ชนิด, วันเริ่ม, วันสิ้นสุด) — รายเดือน/ไตรมาส/ปี (YTD นับเป็นรายปี)"""
    import calendar
    if period == 'MONTHLY':
        return 'M', datetime.date(d.year, d.month, 1), datetime.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])
    if period == 'QUARTERLY':
        q = (d.month - 1) // 3 + 1
        return 'Q', datetime.date(d.year, (q - 1) * 3 + 1, 1), datetime.date(d.year, q * 3, calendar.monthrange(d.year, q * 3)[1])
    return 'Y', datetime.date(d.year, 1, 1), datetime.date(d.year, 12, 31)


def _pending_payout(filters, period_start, period_end):
    """ใบของรอบนี้ที่ยังรอจ่าย (เพิ่มรายการเข้าใบเดิม) / 'PAID' ถ้ารอบนี้จ่ายไปแล้ว / None = ยังไม่มีใบ"""
    existing = RebatePayout.objects.filter(period_start=period_start, period_end=period_end, **filters)
    if existing.exclude(status='PENDING').exists():  # จ่ายแล้ว หรือหักจากเงินลูกค้าแล้ว
        return 'PAID'
    return existing.first()


# สัญญาซื้อ/ขาย: คิดค่าคอมฯ เมื่อใบสั่งซื้อจ่ายครบ / ใบสั่งขายรับเงินครบแล้วเท่านั้น
# รอบของใบ = วันที่จ่าย/รับเงินครบ (วันที่ของรายการเงินล่าสุด) — ใบสรุปเป็นรายการจ่ายเงินแยก ไม่หัก/เพิ่มใน SO/PO
FULLY_PAID = ('Paid', 'SETTLED')


def _delivery_receipts(deliveries):
    """{delivery_id: receipt_id} — รายการส่งของ -> ใบ IV ของรอบส่งของนั้น (SO + วันที่), แถวลดหนี้ -> IV ที่ใบลดหนี้อ้างอิง"""
    so_ids = {d.sales_order_id for d in deliveries}
    by_day = {(so, day): rid for rid, so, day in SalesReceipt.objects.filter(
        sales_order_id__in=so_ids, is_cancelled=False).values_list('id', 'sales_order_id', 'shipped_date')}
    cn_receipt = dict(SalesDeliveryLog.objects.filter(
        pk__in=[d.pk for d in deliveries if d.credit_note_item_id]
    ).values_list('pk', 'credit_note_item__credit_note__receipt_id'))
    return {d.pk: cn_receipt.get(d.pk) if d.credit_note_item_id
            else by_day.get((d.sales_order_id, _delivery_local_date(d.shipped_date)))
            for d in deliveries}


def _condition_deliveries(contract, condition):
    """รายการส่งของของลูกค้าในสัญญา ที่ตรงสินค้า/กลุ่มของเงื่อนไข และยังไม่อยู่ในใบสรุปของเงื่อนไขนี้
    (ยังไม่กรองช่วงสัญญา/สถานะรับเงิน) — ใบเก่าก่อนแยกตามเงื่อนไข (ไม่มีเงื่อนไขผูก) นับว่าใช้ไปแล้วกับทุกเงื่อนไข"""
    from django.db.models import Q
    counted = RebatePayoutItem.objects.filter(
        Q(condition=condition) | Q(condition__isnull=True, payout__sales_condition=condition)
        | Q(condition__isnull=True, payout__sales_condition__isnull=True)).values('delivery_id')
    qs = SalesDeliveryLog.objects.filter(sales_order__customer=contract.customer).exclude(pk__in=counted)
    if condition.type == 'PRODUCT_BASED':
        if condition.product_id:
            qs = qs.filter(product=condition.product)
        elif condition.product_tag_link_id:
            qs = qs.filter(product__tags=condition.product_tag_link)
        else:
            return qs.none()
    return qs


def _uncounted_rebate_deliveries(contract, condition, fully_paid=True):
    """รายการส่งของในช่วงสัญญา ของใบสั่งขายที่รับเงินครบแล้ว ที่ยังไม่อยู่ในใบสรุปของเงื่อนไขนี้
    fully_paid=False: กลับกัน = ใบสั่งขายที่ยังรับเงินไม่ครบ (ยังไม่ถึงกำหนด)"""
    qs = _condition_deliveries(contract, condition).filter(
        shipped_date__date__gte=contract.start_date, shipped_date__date__lte=contract.end_date)
    deliveries = list(qs.select_related('sales_order', 'product'))
    if not deliveries:
        return []
    # รับเงินครบ "ราย IV" (เดิมดูทั้งใบสั่งขาย: SO ของลูกค้าห้าง เช่น Big C มี IV หลายเดือน — ใบใหม่ยังไม่จ่าย
    # ทำให้ IV เก่าที่รับเงินแล้ว (หรือติ๊ก Paid / ขายแฟคตอริ่งแล้วเงินส่วนที่เหลือเข้าแล้ว) ไม่เข้าเงื่อนไขเลย)
    # แถวลดหนี้ตาม IV ที่อ้าง; หา IV ไม่เจอ -> ใช้สถานะของใบสั่งขายเหมือนเดิม
    receipt_of = _delivery_receipts(deliveries)
    states = receipt_payment_states({d.sales_order_id for d in deliveries})

    def is_paid(d):
        state = states.get(receipt_of.get(d.pk))
        if state is not None:
            return state[0] in ('PAID', 'SETTLED')
        return d.sales_order.payment_status in FULLY_PAID
    return [d for d in deliveries if is_paid(d) == fully_paid]


STATE_LABELS = {'PAID': "รับเงินแล้ว", 'SETTLED': "ปิดยอดแล้ว", 'FACTORED': "ขายแฟคตอริ่ง ส่วนที่เหลือยังไม่เข้า",
                'NOT_DUE': "ยังไม่ถึงกำหนด", 'DUE_TODAY': "ครบกำหนดวันนี้", 'OVERDUE': "เกินกำหนด ยังไม่รับเงิน",
                None: "หา IV ไม่เจอ"}


def sales_rebate_diagnosis(contract):
    """A7 ไม่มีรายการให้จ่าย -> ทำไม: ต่อเงื่อนไข นับรายการส่งของที่ตรงสินค้า (ทั้งหมด / ในช่วงสัญญา / อยู่ในใบสรุปแล้ว)
    + สถานะรับเงินของ IV ในช่วงสัญญาที่ยังไม่นับ -> [{'cond', 'matched', 'in_period', 'counted', 'states': [(ชื่อ, จำนวน IV)]}]"""
    result = []
    for cond in contract.conditions.select_related('product', 'product_tag_link'):
        base = SalesDeliveryLog.objects.filter(sales_order__customer=contract.customer)
        if cond.type == 'PRODUCT_BASED':
            if cond.product_id:
                base = base.filter(product=cond.product)
            elif cond.product_tag_link_id:
                base = base.filter(product__tags=cond.product_tag_link)
            else:
                base = base.none()
        in_period = base.filter(shipped_date__date__gte=contract.start_date, shipped_date__date__lte=contract.end_date)
        fresh = list(_condition_deliveries(contract, cond).filter(
            shipped_date__date__gte=contract.start_date, shipped_date__date__lte=contract.end_date))
        receipt_of = _delivery_receipts(fresh) if fresh else {}
        states = receipt_payment_states({d.sales_order_id for d in fresh}) if fresh else {}
        count = {}
        for rid in set(receipt_of.values()):
            label = STATE_LABELS.get((states.get(rid) or (None,))[0], "อื่นๆ")
            count[label] = count.get(label, 0) + 1
        in_period_count = in_period.count()
        result.append({'cond': cond, 'matched': base.count(), 'in_period': in_period_count,
                       'counted': in_period_count - len(fresh), 'states': sorted(count.items())})
    return result


def sales_rebate_notes(contract):
    """A7 ดูก่อนสร้าง: เงื่อนไขที่มีรายการไม่นับเลย -> [{'cond', 'outside': n, 'no_target'}]
    outside = ส่งนอกช่วงวันที่ของสัญญา | no_target = ตามสินค้า/กลุ่ม แต่ไม่ได้เลือกสินค้าหรือกลุ่ม
    (ใบที่ยังรับเงินไม่ครบ แสดงละเอียดแยกส่วน "ยังไม่ถึงกำหนด" ด้วย sales_rebate_candidates(fully_paid=False))"""
    result = []
    for cond in contract.conditions.select_related('product', 'product_tag_link'):
        no_target = cond.type == 'PRODUCT_BASED' and not cond.product_id and not cond.product_tag_link_id
        qs = _condition_deliveries(contract, cond)
        outside = qs.exclude(shipped_date__date__gte=contract.start_date,
                             shipped_date__date__lte=contract.end_date).count()
        if outside or no_target:
            result.append({'cond': cond, 'outside': outside, 'no_target': no_target})
    return result


def contract_unpaid_summary(contract):
    """ยอดตามสัญญาที่ยังไม่ได้จ่าย (หน้า A7/A8 ดูคร่าวๆ ไม่ต้องกดคำนวณ) -> {'not_due'/'new'/'pending': {สกุล: ยอด}}
    not_due = ส่งของ/จ่ายบางงวดแล้ว แต่ใบสั่งขาย/ซื้อยังรับ/จ่ายเงินไม่ครบ (ยังไม่ถึงรอบ ยังสร้างใบสรุปไม่ได้)
    new = ถึงกำหนดแล้ว ยังไม่ได้สร้างใบสรุป | pending = มีใบใน A6 แล้วแต่ยังรอจ่าย"""
    new, not_due = {}, {}
    if isinstance(contract, PurchaseContract):
        for row in purchase_commission_candidates(contract):
            new[row['currency']] = new.get(row['currency'], Decimal(0)) + row['commission']
        for row in purchase_commission_candidates(contract, fully_paid=False):
            not_due[row['currency']] = not_due.get(row['currency'], Decimal(0)) + row['commission']
        payouts = RebatePayout.objects.filter(purchase_contract=contract)
    else:
        for fully_paid, bucket in ((True, new), (False, not_due)):
            total = sum((cond.delivery_rebate(d) for cond in contract.conditions.all()
                         for d in _uncounted_rebate_deliveries(contract, cond, fully_paid)), Decimal(0))
            if total:
                bucket['THB'] = total
        payouts = RebatePayout.objects.filter(contract=contract)
    pending = {}
    for p in payouts.filter(status__in=('PENDING', 'PARTIAL')):  # คงค้าง (หักงวดที่จ่ายแล้ว)
        pending[p.currency] = pending.get(p.currency, Decimal(0)) + p.outstanding
    return {'not_due': not_due, 'new': new, 'pending': pending}


def sales_rebate_candidates(contract, fully_paid=True):
    """Rebate ที่ยังไม่ได้สร้างใบสรุป (A7 ดูก่อนสร้าง) -> [{'cond', 'receipt', 'receipt_id', 'so', 'lines', 'base', 'rebate', ...}]
    1 แถว = 1 ใบส่งของ (IV) ต่อ 1 เงื่อนไข (ติ๊กเลือกจ่ายทีละแถว) — แถวลดหนี้ที่อ้าง IV นั้นติดลบอยู่ใต้ IV เดียวกัน
    fully_paid=False: ใบสั่งขายที่ยังรับเงินไม่ครบ (ยังไม่ถึงกำหนด — แสดงอย่างเดียว ยังสร้างใบสรุปไม่ได้)"""
    from django.db.models import Max
    rows = {}
    for cond in contract.conditions.all():
        deliveries = _uncounted_rebate_deliveries(contract, cond, fully_paid)
        if not deliveries:
            continue
        receipt_of = _delivery_receipts(deliveries)
        receipts = SalesReceipt.objects.in_bulk({rid for rid in receipt_of.values() if rid})
        paid_on = dict(SalesOrder.objects.filter(pk__in={d.sales_order_id for d in deliveries})
                       .annotate(d=Max('payments__payment_date')).values_list('pk', 'd'))
        for d in deliveries:
            rid = receipt_of.get(d.pk) or 0  # 0 = หา IV ไม่เจอ (รวมไว้แถวเดียวต่อ SO)
            row = rows.setdefault((cond.pk, rid, d.sales_order_id if not rid else 0), {
                'cond': cond, 'receipt': receipts.get(rid), 'receipt_id': rid, 'so': d.sales_order,
                'paid_date': paid_on.get(d.sales_order_id), 'lines': [], 'base': Decimal(0), 'rebate': Decimal(0)})
            base, rebate = d.shipment_value or Decimal(0), cond.delivery_rebate(d)
            row['lines'].append({'delivery': d, 'product': d.product, 'qty': d.quantity_shipped, 'base': base,
                                 'rebate': rebate, 'is_cn': bool(d.credit_note_item_id),
                                 'date': _delivery_local_date(d.shipped_date)})
            row['base'] += base
            row['rebate'] += rebate
    result = list(rows.values())
    for row in result:
        row['lines'].sort(key=lambda l: (l['is_cn'], l['date'], l['delivery'].pk))
        row['shipped_date'] = min(l['date'] for l in row['lines'])
    return sorted(result, key=lambda r: (r['shipped_date'], r['receipt'].receipt_number if r['receipt'] else '',
                                         r['cond'].pk))


def create_sales_rebate_payouts(contract, picks=None):
    """A7 -> ใบสรุป Rebate ใน A6 ใบเดียวต่อการกดยืนยัน -> (สร้างใหม่, เพิ่มเข้าใบเดิม, ข้าม)
    นับรายการส่งของของ IV ที่รับเงินครบแล้ว ที่ยังไม่อยู่ในใบสรุปของเงื่อนไขเดียวกัน (แต่ละแถวจำเงื่อนไขของตัวเอง)
    ช่วงยอด = วันส่งของแรก ถึงวันรับเงินครบล่าสุด, กำหนดจ่ายตามรอบจ่ายของสัญญา
    picks: {(เงื่อนไข id, IV id)} ที่ติ๊กเลือกจ่าย (IV id 0 = รายการที่หา IV ไม่เจอ) — None = ทุกรายการ"""
    from django.db import transaction
    from django.db.models import Max
    # 1 ครั้งที่กดยืนยัน = ใบสรุปใน A6 ใบเดียว (ทุก IV / ทุกเงื่อนไขที่ติ๊ก) — หน้า "ใบสรุป" แยกให้เห็นราย IV ยอด อัตรา
    picked = []
    for condition in contract.conditions.all():
        deliveries = _uncounted_rebate_deliveries(contract, condition)
        if picks is not None and deliveries:
            receipt_of = _delivery_receipts(deliveries)
            deliveries = [d for d in deliveries if (condition.pk, receipt_of.get(d.pk) or 0) in picks]
        picked += [(condition, d) for d in deliveries]
    if not picked:
        return 0, 0, 0
    so_ids = {d.sales_order_id for _c, d in picked}
    paid_on = dict(SalesOrder.objects.filter(pk__in=so_ids).annotate(d=Max('payments__payment_date'))
                   .values_list('pk', 'd'))
    shipped = [_delivery_local_date(d.shipped_date) for _c, d in picked]
    period_start = min(shipped)
    period_end = max([period_start] + [_as_date(paid_on[d.sales_order_id]) for _c, d in picked
                                       if paid_on.get(d.sales_order_id)])
    conditions = {c.pk: c for c, _d in picked}
    receipts = set(_delivery_receipts([d for _c, d in picked]).values())
    with transaction.atomic():
        payout = RebatePayout.objects.create(
            contract=contract, sales_condition=next(iter(conditions.values())) if len(conditions) == 1 else None,
            sales_receipt_id=next(iter(receipts)) if len(receipts) == 1 else None,
            period_start=period_start, period_end=period_end,
            payout_date=_contract_payout_date(contract, period_end),
            total_sales_amount=0, rebate_amount=0)
        RebatePayoutItem.objects.bulk_create([
            RebatePayoutItem(payout=payout, delivery=d, condition=c, shipped_date=d.shipped_date,
                             base_amount=d.shipment_value or 0, commission_amount=c.delivery_rebate(d))
            for c, d in picked])
        payout.recalculate_totals()  # bulk_create ไม่ยิง signal
    created, added, skipped = 1, 0, 0
    return created, added, skipped


def _uncounted_commission_logs(contract, cond, fully_paid=True):
    """รายการจ่ายค่าสินค้าของใบสั่งซื้อที่จ่ายครบแล้ว ที่ยังไม่อยู่ในใบสรุปของเงื่อนไขนี้
    fully_paid=False: กลับกัน = ใบสั่งซื้อที่ยังจ่ายไม่ครบ (ยังไม่ถึงกำหนด)"""
    qs = contract.product_payments(any_supplier=cond.type == 'PRODUCT_BASED')
    qs = (qs.filter if fully_paid else qs.exclude)(purchase_order__payment_status__in=FULLY_PAID)
    qs = qs.exclude(commission_items__payout__purchase_condition=cond)
    if cond.type == 'PRODUCT_BASED':
        # นับผู้จำหน่ายทุกราย -> กรองเฉพาะใบที่มีสินค้าเข้าเงื่อนไขก่อน (ไม่ต้องแตกยอดทุกใบ)
        if cond.product_id:
            items = PurchaseItem.objects.filter(product_id=cond.product_id)
        elif cond.product_tag_link_id:
            items = PurchaseItem.objects.filter(product__tags=cond.product_tag_link_id)
        else:
            return []
        qs = qs.filter(purchase_order_id__in=items.values('purchase_order_id'))
    return list(qs.select_related('purchase_order__supplier').order_by('payment_date', 'id'))


def purchase_commission_candidates(contract, fully_paid=True):
    """ค่าคอมฯ ที่ยังไม่ได้สร้างใบสรุป (A8 ดูก่อนสร้าง) -> [{'cond', 'po', 'currency', 'logs', 'lines', 'base', 'commission'}]
    1 แถว = 1 ใบสั่งซื้อต่อ 1 เงื่อนไข (ติ๊กเลือกจ่ายทีละแถว) — รายสินค้ารวมทุกรายการจ่ายของใบนั้น
    fully_paid=False: ใบสั่งซื้อที่ยังจ่ายไม่ครบ (ยังไม่ถึงกำหนด — แสดงอย่างเดียว ยังสร้างใบสรุปไม่ได้)"""
    rows = {}
    for cond in contract.conditions.all():
        for log in _uncounted_commission_logs(contract, cond, fully_paid):
            currency, lines = cond.payment_lines(log)
            if not lines:
                continue
            row = rows.setdefault((cond.pk, log.purchase_order_id, currency), {
                'cond': cond, 'po': log.purchase_order, 'currency': currency, 'logs': [], 'lines': {},
                'base': Decimal(0), 'commission': Decimal(0)})
            row['logs'].append(log)
            for l in lines:  # จ่ายหลายงวด = รวมยอดของสินค้าเดียวกัน
                agg = row['lines'].setdefault(l['product'].pk, {**l, 'qty': Decimal(0), 'base': Decimal(0),
                                                                 'commission': Decimal(0)})
                for k in ('qty', 'base', 'commission'):
                    agg[k] += l[k]
                row['base'] += l['base']
                row['commission'] += l['commission']
    result = list(rows.values())
    for row in result:
        row['lines'] = list(row['lines'].values())
        row['paid_date'] = max(log.payment_date for log in row['logs'])
    return sorted(result, key=lambda r: (r['paid_date'], r['po'].po_number, r['cond'].pk))


def create_purchase_commission_payouts(contract, picks=None):
    """A8 -> ใบสรุปค่าคอมฯ ใน A6 แยกตามเงื่อนไข/รอบ/สกุลเงิน -> (สร้างใหม่, เพิ่มเข้าใบเดิม, ข้าม)
    นับรายการจ่ายค่าสินค้าของใบสั่งซื้อที่จ่ายครบแล้ว ที่ยังไม่อยู่ในใบของเงื่อนไขเดียวกัน
    ต่อคำสั่งซื้อ = 1 ใบสั่งซื้อต่อ 1 ใบสรุป
    picks: {(เงื่อนไข id, ใบสั่งซื้อ id)} ที่ติ๊กเลือกจ่าย — None = ทุกใบ"""
    from django.db import transaction
    from django.db.models import Max
    created = added = skipped = 0
    for cond in contract.conditions.all():
        logs = [log for log in _uncounted_commission_logs(contract, cond)
                if picks is None or (cond.pk, log.purchase_order_id) in picks]
        po_ids = {log.purchase_order_id for log in logs}
        paid_on = dict(PurchaseOrder.objects.filter(pk__in=po_ids).annotate(d=Max('payment_logs__payment_date'))
                       .values_list('pk', 'd'))
        groups = {}
        for log in logs:
            currency, lines = cond.payment_lines(log)
            if not lines:
                continue
            day = paid_on[log.purchase_order_id]
            if cond.period == 'PER_ORDER':
                key = ('O', log.purchase_order_id, None)
            else:
                key = _contract_period(cond.period, day)
            groups.setdefault((key, currency), []).append(
                (log, sum(l['base'] for l in lines), sum(l['commission'] for l in lines)))

        for ((kind, a, b), currency), rows in groups.items():
            po_id = a if kind == 'O' else None
            if kind == 'O':
                period_start, period_end = rows[0][0].payment_date, paid_on[po_id]
            else:
                period_start, period_end = a, b
            with transaction.atomic():
                payout = None
                if kind != 'O':
                    payout = _pending_payout({'purchase_condition': cond, 'currency': currency}, period_start, period_end)
                    if payout == 'PAID':
                        skipped += 1  # รอบนี้จ่ายไปแล้ว — ไม่แก้ยอดย้อนหลัง
                        continue
                if payout is None:
                    payout = RebatePayout.objects.create(
                        purchase_contract=contract, purchase_condition=cond, purchase_order_id=po_id,
                        currency=currency, period_start=period_start, period_end=period_end,
                        payout_date=_contract_payout_date(contract, period_end),
                        total_sales_amount=0, rebate_amount=0)
                    created += 1
                else:
                    added += 1
                for log, base, commission in rows:
                    PurchaseCommissionItem.objects.create(payout=payout, payment=log, base_amount=base,
                                                          commission_amount=commission)
    return created, added, skipped


@receiver(post_save, sender=PurchaseCommissionItem)
@receiver(post_delete, sender=PurchaseCommissionItem)
def recalc_payout_on_purchase_item_change(sender, instance, **kwargs):
    try:
        instance.payout.recalculate_totals()
    except RebatePayout.DoesNotExist:
        pass


# ============================================================
# B5. ใบเสนอราคาซื้อ (Purchase Quotation)
# ============================================================
class PurchaseQuotation(models.Model):
    pq_number = models.CharField(max_length=50, unique=True, editable=False)
    supplier = models.ForeignKey('Supplier', on_delete=models.CASCADE, verbose_name="ผู้จำหน่าย")
    quote_date = models.DateField(default=datetime.date.today, db_index=True, verbose_name="วันที่ใบเสนอราคา")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def save(self, *args, **kwargs):
        if not self.pq_number:
            self.pq_number = generate_number('PQ', PurchaseQuotation, 'pq_number')
        super().save(*args, **kwargs)

    def __str__(self):
        return self.pq_number

    class Meta:
        verbose_name = "ใบเสนอราคาซื้อ"
        verbose_name_plural = "P3. ใบเสนอราคาซื้อ (Purchase Quotation)"


class PurchaseQuotationItem(models.Model):
    quotation = models.ForeignKey(PurchaseQuotation, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")
    new_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="ราคาซื้อใหม่")

    def __str__(self):
        return f"{self.product.name} @ {self.new_price}"

    class Meta:
        unique_together = ('quotation', 'product')


# ============================================================
# B6. ใบเสนอราคาขาย (Sales Quotation)
# ============================================================
class SalesQuotation(models.Model):
    sq_number = models.CharField(max_length=50, unique=True, editable=False)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, verbose_name="ลูกค้า")
    quote_date = models.DateField(default=datetime.date.today, db_index=True, verbose_name="วันที่ใบเสนอราคา")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def save(self, *args, **kwargs):
        if not self.sq_number:
            self.sq_number = generate_number('SQ', SalesQuotation, 'sq_number')
        super().save(*args, **kwargs)

    def __str__(self):
        return self.sq_number

    class Meta:
        verbose_name = "ใบเสนอราคาขาย"
        verbose_name_plural = "S3. ใบเสนอราคาขาย (Sales Quotation)"


class SalesQuotationItem(models.Model):
    quotation = models.ForeignKey(SalesQuotation, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="สินค้า")
    barcode = models.ForeignKey('ProductBarcode', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="บาร์โค้ด (ถ้าระบุ)")
    new_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name="ราคาขายใหม่")

    def __str__(self):
        return f"{self.product.name} @ {self.new_price}"

    class Meta:
        unique_together = ('quotation', 'product')
        pass


# ============================================================
# การเงิน (M): สมุดบัญชี + รายการเดินบัญชี
# ============================================================
# รายการเดินบัญชี (BankTransaction) ส่วนใหญ่ "สร้างเอง" ผ่าน signal จากเอกสารต้นทาง:
#   - รับเงินขาย / หัก DC-Rebate (SalesPayment — หน้า A4, A5)
#   - จ่ายเงินซื้อ (PurchasePaymentLog — หน้า A3)
#   - จ่าย Rebate ตามสัญญา (RebatePayout สถานะ "จ่ายแล้ว" — หน้า A6)
#   - รับเงินกู้ / ผ่อนชำระเงินกู้ตามตารางผ่อนที่ถึงกำหนด (Loan / LoanInstallment — หน้า M3)
# แก้/ลบที่ต้นทาง -> แถวในสมุดตามเอง (OneToOne CASCADE) ส่วนรายการอื่น (ค่าธรรมเนียม, โอนระหว่างบัญชี ฯลฯ) บันทึกเองได้
# amount เก็บแบบมีเครื่องหมาย: + เงินเข้า, - เงินออก
class BankAccount(models.Model):
    ACCOUNT_TYPES = [
        ('SAVINGS', 'ออมทรัพย์'),
        ('CURRENT', 'กระแสรายวัน (เช็ค)'),
        ('CREDIT', 'เครดิต'),
        ('CASH', 'เงินสด'),
        ('FACTORING', 'แฟคตอริ่ง'),
    ]
    name = models.CharField(max_length=100, verbose_name="ชื่อบัญชี")
    account_type = models.CharField(max_length=20, choices=ACCOUNT_TYPES, default='SAVINGS', verbose_name="ประเภทบัญชี")
    bank_name = models.CharField(max_length=100, blank=True, verbose_name="ธนาคาร/สถาบัน")
    branch = models.CharField(max_length=100, blank=True, verbose_name="สาขา")
    account_number = models.CharField(max_length=50, blank=True, verbose_name="เลขที่บัญชี")
    opening_balance = models.DecimalField(max_digits=18, decimal_places=4, default=0,
                                          verbose_name="ยอดยกมา",
                                          help_text="ยอดเงินในบัญชี ณ วันที่ยอดยกมา (บัญชีเครดิตที่ใช้ไปแล้วใส่ติดลบ)")
    # รายการก่อนวันนี้ยังแสดงในรายการเดินบัญชี แต่ไม่นับรวมยอดคงเหลือ (ยอดยกมาครอบคลุมแล้ว)
    opening_date = models.DateField(default=datetime.date.today, verbose_name="วันที่ยอดยกมา",
                                    help_text="รายการก่อนวันนี้ไม่นับรวมในยอดคงเหลือ (รวมอยู่ในยอดยกมาแล้ว)")
    is_default = models.BooleanField(default=False, verbose_name="บัญชีหลัก",
                                     help_text="รายการรับ/จ่ายที่ไม่ได้เลือกบัญชี (เช่น ยืนยันยอดจาก A5) จะเข้าบัญชีนี้")
    is_active = models.BooleanField(default=True, verbose_name="ใช้งาน")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")

    # ── เฉพาะบัญชีเครดิต ──
    credit_limit = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True,
                                       validators=[MinValueValidator(0)], verbose_name="วงเงินเครดิต")
    due_day = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="วันครบกำหนดชำระ (ทุกวันที่)",
                                               help_text="1-31 (เดือนที่ไม่มีวันนั้นใช้วันสิ้นเดือน)")
    overdue_interest_rate = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True,
                                                validators=[MinValueValidator(0)],
                                                verbose_name="ดอกเบี้ยเมื่อเกินกำหนด (% ต่อปี)")

    # ── เฉพาะบัญชีแฟคตอริ่ง ──
    linked_account = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                       verbose_name="บัญชีที่ผูกรับเงินโอน")
    factoring_interest_rate = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True,
                                                  validators=[MinValueValidator(0)],
                                                  verbose_name="ดอกเบี้ยแฟคตอริ่ง (% ต่อปี)",
                                                  help_text="คิดจากยอดเบิก ตั้งแต่วันรับเงินเบิกถึงวันที่ลูกค้าจ่าย")
    advance_percent = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True,
                                          validators=[MinValueValidator(0), MaxValueValidator(100)],
                                          verbose_name="% เบิกล่วงหน้า", help_text="เช่น 75 = จ่ายเข้าบัญชีที่ผูก 75%")
    factoring_fee_percent = models.DecimalField(
        max_digits=7, decimal_places=4, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="% ค่าธรรมเนียม",
        help_text="คิดจากยอดที่ขาย หักจากเงินเบิกล่วงหน้า เช่น ขาย 1,000 เบิก 80% ค่าธรรมเนียม 5% -> ได้รับ 800 - 50 = 750")
    factoring_fee_minimum = models.DecimalField(
        max_digits=12, decimal_places=4, default=0, validators=[MinValueValidator(0)],
        verbose_name="ค่าธรรมเนียมขั้นต่ำ ต่อลูกหนี้",
        help_text="ต่อลูกหนี้ต่อวันเงินเบิก (Batch) — % ค่าธรรมเนียมได้น้อยกว่านี้ เก็บเท่านี้ (0 = ไม่มีขั้นต่ำ)")
    factoring_wht_percent = models.DecimalField(
        max_digits=7, decimal_places=4, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="% ภาษีหัก ณ ที่จ่าย (แฟคตอริ่งคืน)",
        help_text="ภาษีค้างคืน = (ค่าโอนสิทธิเรียกร้อง + ค่าธรรมเนียม) ของเอกสารรับซื้อหนี้ × % นี้ "
                  "— ใส่เข้าเอกสารที่แฟคตอริ่งคืนด้วย action \"คำนวณภาษีหัก ณ ที่จ่าย\"")
    settle_business_days = models.PositiveSmallIntegerField(
        default=2, verbose_name="รับส่วนที่เหลือหลังลูกค้าจ่าย (วันทำการ)",
        help_text="นับข้ามวันหยุด (เสาร์-อาทิตย์, 31 ธ.ค., 1 ม.ค.) เช่น 2: ลูกค้าจ่ายวันศุกร์ -> ได้รับวันอังคาร")
    INTEREST_TIMINGS = [
        ('UPFRONT', 'หักดอกเบี้ยทันที (วันที่จ่ายเงินเบิก)'),
        ('LATER', 'หักดอกเบี้ยภายหลัง (วันที่ลูกค้าจ่าย)'),
    ]
    factoring_interest_timing = models.CharField(
        max_length=10, choices=INTEREST_TIMINGS, default='UPFRONT', verbose_name="การหักดอกเบี้ย",
        help_text="ทันที: หักจากเงินเบิกวันที่แฟคตอริ่งจ่ายเงินให้เรา (คิดล่วงหน้าถึงวันที่ลูกค้าจ่าย) เช่น ไอร่า / "
                  "ภายหลัง: หักจากส่วนที่เหลือตอนลูกค้าจ่าย")
    FACTORING_DOC_FORMS = [('AIRA', 'ไอร่า (DETAILS OF DEBTS PURCHASED)')]
    factoring_doc_form = models.CharField(
        max_length=20, choices=FACTORING_DOC_FORMS, default='AIRA', verbose_name="แบบฟอร์มเอกสาร",
        help_text="รูปแบบเอกสารรายการรับซื้อหนี้ในหน้า \"รายการเอกสาร\" (แต่ละแฟคตอริ่งมีฟอร์มของตัวเองได้)")

    class Meta:
        verbose_name = "สมุดบัญชี"
        verbose_name_plural = "M1. สมุดบัญชี"
        ordering = ('-is_default', 'name')

    def __str__(self):
        label = f"{self.name} ({self.get_account_type_display()})"
        return f"{label} {self.account_number}" if self.account_number else label

    def clean(self):
        errors = {}
        if self.account_type == 'CREDIT':
            if self.credit_limit is None:
                errors['credit_limit'] = "บัญชีเครดิตต้องระบุวงเงิน"
            if not self.due_day:
                errors['due_day'] = "บัญชีเครดิตต้องระบุวันครบกำหนด"
        if self.due_day is not None and not 1 <= self.due_day <= 31:
            errors['due_day'] = "ระบุวันที่ 1-31"
        if self.account_type == 'FACTORING':
            if not self.linked_account_id:
                errors['linked_account'] = "บัญชีแฟคตอริ่งต้องผูกบัญชีรับเงินโอน"
            elif self.linked_account_id == self.pk or self.linked_account.account_type == 'FACTORING':
                errors['linked_account'] = "ต้องเป็นบัญชีอื่นที่ไม่ใช่บัญชีแฟคตอริ่ง"
            if self.advance_percent is None:
                errors['advance_percent'] = "ระบุ % เบิกล่วงหน้า"
            if self.factoring_interest_rate is None:
                errors['factoring_interest_rate'] = "ระบุ % ดอกเบี้ย (0 ได้)"
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            BankAccount.objects.filter(is_default=True).exclude(pk=self.pk).update(is_default=False)

    def next_due_date(self, today=None):
        """บัญชีเครดิต: วันครบกำหนดชำระรอบถัดไป (วันนี้หรือหลังจากนี้)"""
        if not self.due_day:
            return None
        today = today or datetime.date.today()
        this_month = add_months(today.replace(day=1), 0, self.due_day)
        return this_month if this_month >= today else add_months(today.replace(day=1), 1, self.due_day)

    @property
    def current_balance(self):
        # ยอดคงเหลือ ณ วันนี้ — รายการวันที่ล่วงหน้า (เช่น ส่วนที่เหลือแฟคตอริ่ง) ยังไม่นับจนถึงวัน
        moved = self.transactions.filter(txn_date__gte=self.opening_date,
                                         txn_date__lte=timezone.localdate()).aggregate(t=Sum('amount'))['t']
        return self.opening_balance + (moved or 0)


class FactoringDocAdjustment(models.Model):
    """ค่าที่กรอกเองต่อเอกสารรับซื้อหนี้ (บัญชีแฟคตอริ่ง + วันเงินเบิกเข้า) — ภาษีหัก ณ ที่จ่ายตามเอกสารจริง"""
    bank_account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name='factoring_doc_adjustments')
    doc_date = models.DateField()
    wht_amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True,
                                     validators=[MinValueValidator(0)], verbose_name="ภาษีหัก ณ ที่จ่าย")
    # ภาษีหัก ณ ที่จ่ายของเอกสารนี้ แฟคตอริ่งคืนแล้วในเอกสารไหน (ว่าง = ยังค้าง) — action "คำนวณภาษีหัก ณ ที่จ่าย" (M1)
    wht_cleared_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='wht_cleared_docs')

    class Meta:
        unique_together = ('bank_account', 'doc_date')
        verbose_name = "ปรับยอดเอกสารแฟคตอริ่ง"
        verbose_name_plural = "ปรับยอดเอกสารแฟคตอริ่ง"


def default_bank_account_id():
    return BankAccount.objects.filter(is_default=True, is_active=True).values_list('id', flat=True).first()


class BankTransactionCategory(models.Model):
    """หมวดของรายการที่บันทึกเอง (ค่าแรง, เงินเดือน, ค่าเช่า ...) — เพิ่มเองได้"""
    name = models.CharField(max_length=100, unique=True, verbose_name="ชื่อหมวด")

    class Meta:
        verbose_name = "หมวดรายการเดินบัญชี"
        verbose_name_plural = "หมวดรายการเดินบัญชี"
        ordering = ('name',)

    def __str__(self):
        return self.name


class SubmitOnce(models.Model):
    """รหัสฟอร์มที่ส่งเข้ามาแล้ว (SubmitOnceMiddleware) — กันคำขอเดิมที่ถูกส่งซ้ำบันทึกซ้ำ"""
    token = models.CharField(max_length=64, primary_key=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    done = models.BooleanField(default=False)

    @classmethod
    def cleanup(cls):
        cls.objects.filter(created_at__lt=timezone.now() - datetime.timedelta(days=1)).delete()


class BankPartyHidden(models.Model):
    """ชื่อ บริษัท/บุคคล ที่ผู้ใช้กด x ลบออกจากรายการแนะนำ (M2) — ถ้าบันทึกชื่อนี้ใหม่หลัง hidden_at จะกลับมาขึ้นอีก"""
    name = models.CharField(max_length=255, unique=True)
    hidden_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return self.name


class BankTransaction(models.Model):
    SOURCE_CHOICES = [
        ('MANUAL', 'บันทึกเอง'),
        ('SALES_PAYMENT', 'รับเงินขาย (A4/A5)'),
        ('DC_REBATE', 'หัก DC/Rebate (A5)'),
        ('PURCHASE_PAYMENT', 'จ่ายเงินซื้อ (A3)'),
        ('REBATE_PAYOUT', 'จ่าย Rebate ตามสัญญา (A6)'),
        ('PURCHASE_COMMISSION', 'จ่ายค่าคอมฯ ตามสัญญาซื้อ (A6)'),
        ('LOAN_DISBURSE', 'รับเงินกู้ (M3)'),
        ('LOAN_PAYMENT', 'ผ่อนชำระเงินกู้ (M3)'),
        ('FACTORING', 'แฟคตอริ่ง: ดอกเบี้ย/โอนเข้าบัญชีที่ผูก'),
        ('TRANSFER', 'โอนระหว่างบัญชี (อีกฝั่ง)'),
        ('CHARGE', 'ค่าธรรมเนียม/ค่าใช้จ่ายของรายการ'),
    ]
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='transactions', verbose_name="สมุดบัญชี")
    txn_date = models.DateField(default=datetime.date.today, db_index=True, verbose_name="วันที่")
    amount = models.DecimalField(max_digits=18, decimal_places=4, verbose_name="จำนวนเงิน (+เข้า / -ออก)")
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='MANUAL', editable=False,
                                   db_index=True, verbose_name="ที่มา")
    reference = models.CharField(max_length=100, blank=True, verbose_name="เอกสารอ้างอิง")
    party = models.CharField(max_length=255, blank=True, verbose_name="บริษัท/บุคคล")
    category = models.ForeignKey(BankTransactionCategory, on_delete=models.PROTECT, null=True, blank=True,
                                 verbose_name="หมวด")
    description = models.CharField(max_length=255, blank=True, verbose_name="รายละเอียด")
    sales_payment = models.OneToOneField(SalesPayment, null=True, blank=True, on_delete=models.CASCADE,
                                         related_name='bank_txn', editable=False)
    purchase_payment = models.OneToOneField(PurchasePaymentLog, null=True, blank=True, on_delete=models.CASCADE,
                                            related_name='bank_txn', editable=False)
    # แถวเก่า (ก่อนจ่ายเป็นงวด) — ย้ายไป rebate_installment ใน migration แล้ว
    rebate_payout = models.OneToOneField(RebatePayout, null=True, blank=True, on_delete=models.CASCADE,
                                         related_name='bank_txn', editable=False)
    rebate_installment = models.OneToOneField('RebatePayoutPayment', null=True, blank=True, on_delete=models.CASCADE,
                                              related_name='bank_txn', editable=False)
    loan_drawdown = models.OneToOneField('LoanDrawdown', null=True, blank=True, on_delete=models.CASCADE,
                                         related_name='bank_txn', editable=False)
    # ปรับยอดหัก DC/Rebate ของรอบเดือน (ลูกค้าไม่ได้จ่ายผ่านแฟคตอริ่งเดือนนั้น -> แถวแยกในบัญชีหลัก)
    deduction_adjustment = models.OneToOneField('DeductionAdjustment', null=True, blank=True,
                                                on_delete=models.CASCADE, related_name='bank_txn', editable=False)
    loan_installment = models.OneToOneField('LoanInstallment', null=True, blank=True, on_delete=models.CASCADE,
                                            related_name='bank_txn', editable=False)
    # แถวที่ระบบสร้างตามแถวรับเงินแฟคตอริ่ง (ADVANCE/REMAINDER) — 1 แถวรับเงินมีได้หลายแถว (ดอกเบี้ย/โอนออก/โอนเข้า)
    factoring_payment = models.ForeignKey(SalesPayment, null=True, blank=True, on_delete=models.CASCADE,
                                          related_name='factoring_txns', editable=False)
    # โอนระหว่างบัญชี: แถวฝั่งบัญชีปลายทาง (source TRANSFER) ชี้กลับไปแถวที่ผู้ใช้บันทึก — แก้/ลบที่แถวต้นเท่านั้น
    transfer_peer = models.OneToOneField('self', null=True, blank=True, on_delete=models.CASCADE,
                                         related_name='transfer_mirror', editable=False)
    # แถวรวมค่าธรรมเนียม/ดอกเบี้ยแฟคตอริ่งต่อบัญชีต่อวัน (rebuild_factoring_charges) — ไม่ผูกแถวรับเงินใดแถวหนึ่ง
    FACTORING_CHARGES = [('FEE', 'ค่าธรรมเนียมแฟคตอริ่ง'), ('INTEREST', 'ดอกเบี้ยแฟคตอริ่ง'),
                         ('REFUND', 'ค่าโอนสิทธิส่งคืน')]
    factoring_charge = models.CharField(max_length=10, choices=FACTORING_CHARGES, blank=True, default='',
                                        editable=False)
    # รายการรวมของการชำระหลายใบพร้อมกัน (ชุดเดียวกับ SalesPayment/PurchasePaymentLog.batch_ref)
    batch_ref = models.CharField(max_length=32, blank=True, default='', db_index=True, editable=False)
    # ค่าธรรมเนียม/ค่าอื่นๆ ของรายการนี้ (บันทึกเอง: ช่องในฟอร์ม / รับ-จ่ายจาก SO-PO-แฟคตอริ่ง: หน้ารายละเอียด)
    # ยอดเป็นสกุล charge_currency -> ลงสมุดเป็นแถวลูก (source CHARGE) เงินออกเสมอ: รับเงินโดนหัก / จ่ายเงินโดนเก็บเพิ่ม
    charge_fee = models.DecimalField(max_digits=18, decimal_places=4, default=0, validators=[MinValueValidator(0)],
                                     verbose_name="ค่าธรรมเนียมโอน")
    charge_other_label = models.CharField(max_length=100, blank=True, default='', verbose_name="ค่าอื่นๆ (ระบุ)")
    charge_other = models.DecimalField(max_digits=18, decimal_places=4, default=0, validators=[MinValueValidator(0)],
                                       verbose_name="ค่าอื่นๆ")
    charge_currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='THB',
                                       verbose_name="สกุลเงินค่าธรรมเนียม")
    charge_rate = _exchange_rate_field()
    # แถวลูกของ charge_fee / charge_other — สมุด/วันที่/อ้างอิงตามแถวแม่ (sync_txn_charges)
    charge_parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE,
                                      related_name='charge_rows', editable=False)
    CHARGE_KINDS = [('FEE', 'ค่าธรรมเนียม'), ('OTHER', 'ค่าอื่นๆ')]
    charge_kind = models.CharField(max_length=10, choices=CHARGE_KINDS, blank=True, default='', editable=False)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
                                   verbose_name="ผู้บันทึก")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "รายการเดินบัญชี"
        verbose_name_plural = "M2. รายการเดินบัญชี"
        ordering = ('-txn_date', '-id')

    def __str__(self):
        return f"{self.txn_date:%d/%m/%Y} {self.amount:,.2f}"

    @property
    def source_obj(self):
        return (self.sales_payment or self.purchase_payment or self.rebate_payout or self.rebate_installment
                or self.loan_drawdown or self.loan_installment or self.factoring_payment)

    @property
    def is_account_locked(self):
        # สมุดบัญชีของแถวเงินกู้/แฟคตอริ่ง ระบบกำหนดเอง (เงินกู้: หน้า M3, แฟคตอริ่ง: บัญชีที่ผูกใน M1)
        return bool(self.loan_drawdown_id or self.loan_installment_id or self.factoring_payment_id
                    or self.transfer_peer_id or self.source_type == 'FACTORING' or self.batch_ref
                    or self.charge_parent_id)

    @property
    def is_factoring_transfer(self):
        # รับโอนจากแฟคตอริ่ง (รวมต่อวัน) ในบัญชีที่ผูก — rebuild_factoring_transfers
        return (self.source_type == 'FACTORING' and not self.factoring_payment_id and not self.transfer_peer_id
                and not self.factoring_charge)

    @property
    def has_detail(self):
        """บันทึกเอง / รับ-จ่ายจาก SO-PO-แฟคตอริ่ง (เดี่ยวหรือรวม) -> มีหน้ารายละเอียด (ดูเอกสาร + กรอกค่าธรรมเนียม)"""
        return bool(self.source_type == 'MANUAL' or self.sales_payment_id or self.purchase_payment_id
                    or self.batch_ref or self.is_factoring_transfer)

    def charge_lines(self):
        """[(ชนิด, ชื่อ, ยอดตามสกุลที่กรอก, ยอดบาท)] เฉพาะที่มียอด"""
        rate = self.charge_rate if self.charge_currency != 'THB' and self.charge_rate else Decimal(1)
        lines = []
        if self.charge_fee:
            lines.append(('FEE', 'ค่าธรรมเนียม', self.charge_fee, round_money(self.charge_fee * rate)))
        if self.charge_other:
            lines.append(('OTHER', self.charge_other_label or 'ค่าอื่นๆ', self.charge_other,
                          round_money(self.charge_other * rate)))
        return lines


def sync_txn_charges(txn):
    """แถวค่าธรรมเนียม/ค่าอื่นๆ ของรายการ: สมุด/วันที่/อ้างอิงตามแถวแม่ ยอดเป็นเงินออก (ไม่มียอดแล้วลบทิ้ง)"""
    lines = {kind: (label, thb) for kind, label, _amount, thb in txn.charge_lines()}
    existing = {c.charge_kind: c for c in txn.charge_rows.all()}
    for kind, row in existing.items():
        if kind not in lines:
            BankTransaction.objects.filter(pk=row.pk).delete()
    for kind, (label, thb) in lines.items():
        fields = {'bank_account_id': txn.bank_account_id, 'txn_date': txn.txn_date, 'amount': -thb,
                  'reference': txn.reference, 'party': txn.party,
                  'description': (f"{label} ({txn.description})" if txn.description else label)[:255]}
        row = existing.get(kind)
        if row is None:
            BankTransaction.objects.create(charge_parent=txn, charge_kind=kind, source_type='CHARGE',
                                           created_by_id=txn.created_by_id, **fields)
        elif any(getattr(row, k) != v for k, v in fields.items()):
            BankTransaction.objects.filter(pk=row.pk).update(**fields)


def resync_txn_charges(txn_ids):
    # หลัง .update() แถวแม่ (ไม่ผ่าน post_save) เช่น ย้ายสมุดบัญชี / แก้ยอด-คำอธิบายรายการรวม
    for txn in (BankTransaction.objects.filter(pk__in=list(txn_ids))
                .filter(models.Q(charge_fee__gt=0) | models.Q(charge_other__gt=0))):
        sync_txn_charges(txn)


@receiver(post_save, sender=BankTransaction)
def _txn_charges_follow(sender, instance, created, **kwargs):
    if instance.charge_parent_id or (created and not (instance.charge_fee or instance.charge_other)):
        return
    sync_txn_charges(instance)


@receiver(post_delete, sender=BankTransaction)
def _charge_row_deleted(sender, instance, **kwargs):
    # ลบแถวค่าธรรมเนียมเองจาก M2 -> ล้างยอดที่แถวแม่ด้วย (ไม่งั้นแก้แถวแม่ครั้งหน้าจะสร้างกลับมา)
    if instance.charge_parent_id:
        field = 'charge_fee' if instance.charge_kind == 'FEE' else 'charge_other'
        BankTransaction.objects.filter(pk=instance.charge_parent_id).update(**{field: 0})


@receiver(post_delete, sender=BankTransaction)
def _delete_transfer_pair(sender, instance, **kwargs):
    # ลบแถวฝั่งปลายทางของการโอน -> ลบแถวต้นด้วย (ฝั่งกลับกัน CASCADE จัดการให้แล้ว) กันเหลือข้างเดียว
    if instance.transfer_peer_id:
        BankTransaction.objects.filter(pk=instance.transfer_peer_id).delete()


def _as_date(value):
    # A5 ใส่ timezone.now() (datetime) ลง DateField — ค่าใน instance ยังเป็น datetime อยู่
    return value.date() if isinstance(value, datetime.datetime) else value


@receiver(models.signals.pre_save, sender=SalesPayment)
@receiver(models.signals.pre_save, sender=PurchasePaymentLog)
def _payment_default_bank_account(sender, instance, **kwargs):
    # รายการหัก DC/Rebate ที่ลูกค้าจ่ายเดือนนั้นผ่านแฟคตอริ่ง: resync_factoring_month ย้ายไปบัญชีแฟคตอริ่งให้เอง
    if instance.pk is None and not instance.bank_account_id:
        # รับเงินขาย: เข้าบัญชีรับโอนของลูกค้าก่อน (ไม่ตั้ง = บัญชีหลัก)
        customer = getattr(getattr(instance, 'order', None), 'customer', None) if sender is SalesPayment else None
        if customer is not None and customer.receiving_account_id and not instance.deduction_kind:
            instance.bank_account_id = customer.receiving_account_id
        else:
            instance.bank_account_id = default_bank_account_id()


def _is_factoring_account_id(account_id):
    return bool(account_id) and BankAccount.objects.filter(pk=account_id, account_type='FACTORING').exists()


def rebuild_payment_batch(ref):
    """ชำระครบหลายใบพร้อมกัน (action A3/A4) = เงินก้อนเดียว: 1 รายการต่อ (สมุดบัญชี, วันที่) ของชุด
    รายการเข้าบัญชีแฟคตอริ่งไม่รวม (สมุดแฟคตอริ่งแสดงราย IV) — กดยอดเงินในหน้า M2 ดูว่ามาจาก SO/PO ไหน"""
    if not ref:
        return
    groups = {}
    for p in SalesPayment.objects.filter(batch_ref=ref).select_related('order__customer', 'bank_account'):
        if p.bank_account_id and p.bank_account.account_type == 'FACTORING':
            continue
        groups.setdefault((p.bank_account_id, _as_date(p.payment_date), 'SALES_PAYMENT'), []).append(
            (round_money(p.amount), p.order.so_number or '', p.order.customer.company_name if p.order.customer_id else ''))
    for p in PurchasePaymentLog.objects.filter(batch_ref=ref).select_related('purchase_order__supplier'):
        po = p.purchase_order
        groups.setdefault((p.bank_account_id, _as_date(p.payment_date), 'PURCHASE_PAYMENT'), []).append(
            (-p.amount_thb, po.po_number or '', po.supplier.company_name if po.supplier_id else ''))
    for i in (RebatePayoutPayment.objects.filter(batch_ref=ref, method='SEPARATE')
              .select_related('payout__contract__customer', 'payout__purchase_contract__supplier', 'payout__customer')):
        kind = 'PURCHASE_COMMISSION' if i.payout.purchase_contract_id else 'REBATE_PAYOUT'
        groups.setdefault((i.bank_account_id, _as_date(i.paid_date), kind), []).append(
            (-i.amount_thb, i.payout.display_name, i.payout.party_name))
    existing = {(t.bank_account_id, t.txn_date, t.source_type): t for t in BankTransaction.objects.filter(batch_ref=ref)}
    for key, rows in groups.items():
        account_id, day, kind = key
        parties = {party for _, _, party in rows}
        refs = ', '.join(r for _, r, _ in rows if r)
        fields = {
            'amount': sum((a for a, _, _ in rows), Decimal(0)),
            'reference': f"รวม {len(rows)} รายการ",
            'party': parties.pop() if len(parties) == 1 else f"{len(parties)} ราย",
            'description': (f"{'รับเงินรวม' if kind == 'SALES_PAYMENT' else 'จ่ายตามสัญญารวม' if kind in ('REBATE_PAYOUT', 'PURCHASE_COMMISSION') else 'จ่ายเงินรวม'}"
                            f": {refs}")[:255],
        }
        row = existing.pop(key, None)
        if row is None:
            BankTransaction.objects.create(bank_account_id=account_id, txn_date=day, source_type=kind,
                                           batch_ref=ref, **fields)
        elif any(getattr(row, k) != v for k, v in fields.items()):
            BankTransaction.objects.filter(pk=row.pk).update(**fields)
            resync_txn_charges([row.pk])
    for row in existing.values():
        row.delete()


@receiver(post_save, sender=SalesPayment)
def sync_sales_payment_ledger(sender, instance, **kwargs):
    if instance.batch_ref and not _is_factoring_account_id(instance.bank_account_id):
        BankTransaction.objects.filter(sales_payment=instance).delete()
        rebuild_payment_batch(instance.batch_ref)
        return
    order = instance.order
    remark = instance.remark or ''
    is_deduction = instance.amount < 0 and ('DC' in remark or 'Rebate' in remark)
    BankTransaction.objects.update_or_create(sales_payment=instance, defaults={
        'bank_account_id': instance.bank_account_id,
        'txn_date': _as_date(instance.payment_date),
        'amount': round_money(instance.amount),  # ต้นทางเก็บ 2 ตำแหน่ง (A5 ส่งยอด VAT มาเกิน) ให้ตรงกัน
        'source_type': 'DC_REBATE' if is_deduction else 'SALES_PAYMENT',
        'reference': order.so_number or '',
        'party': order.customer.company_name if order.customer_id else '',
        'description': (remark or 'รับเงินขาย')[:255],
    })
    if instance.batch_ref:
        rebuild_payment_batch(instance.batch_ref)  # ย้ายไปบัญชีแฟคตอริ่ง -> ออกจากรายการรวม


@receiver(post_save, sender=PurchasePaymentLog)
def _intl_po_paid_status(sender, instance, **kwargs):
    # P4 (ต่างประเทศ): บันทึกจ่ายเงินครั้งแรกใน A3 -> สถานะ Tracking ขยับเป็น Paid (แทน action "จ่ายเงินแล้ว" เดิม)
    PurchaseOrder.objects.filter(pk=instance.purchase_order_id, supplier__type='International',
                                 status__in=('Pending', 'Confirmed', 'Ordered')).update(status='Paid')


@receiver(post_save, sender=PurchasePaymentLog)
def sync_purchase_payment_ledger(sender, instance, **kwargs):
    if instance.batch_ref:
        BankTransaction.objects.filter(purchase_payment=instance).delete()
        rebuild_payment_batch(instance.batch_ref)
        return
    po = instance.purchase_order
    BankTransaction.objects.update_or_create(purchase_payment=instance, defaults={
        'bank_account_id': instance.bank_account_id,
        'txn_date': _as_date(instance.payment_date),
        'amount': -instance.amount_thb,  # สกุลต่างประเทศ -> บาท ด้วยเรทตอนจ่าย
        'source_type': 'PURCHASE_PAYMENT',
        'reference': po.po_number or '',
        'party': po.supplier.company_name if po.supplier_id else '',
        'description': (instance.notes or 'จ่ายเงินซื้อ')[:255],
        'created_by_id': instance.user_id,
    })


@receiver(post_save, sender=PurchasePaymentLog)
@receiver(post_delete, sender=PurchasePaymentLog)
@receiver(post_save, sender=PurchaseItem)
@receiver(post_delete, sender=PurchaseItem)
@receiver(post_delete, sender=SalesPayment)
@receiver(post_save, sender=SalesItem)
@receiver(post_delete, sender=SalesItem)
def _refresh_order_payment_status(sender, instance, **kwargs):
    # สถานะการเงิน PO/SO คำนวณจากรายการจ่าย/รับเงินเทียบยอดสุทธิเสมอ ไม่ว่าเพิ่ม/แก้/ลบจากหน้าไหน
    # (SalesPayment.save อัปเดตเองอยู่แล้ว / ลบใบทั้งใบ -> ไม่มีใบให้อัปเดต)
    if sender is SalesPayment and _in_factoring_bulk():
        return  # cancel_factoring_sales อัปเดตเองตอนจบ
    if sender in (PurchasePaymentLog, PurchaseItem):
        order = PurchaseOrder.objects.filter(pk=instance.purchase_order_id).first()
    else:
        order = SalesOrder.objects.filter(pk=instance.order_id if sender is SalesPayment else instance.sales_order_id).first()
    if order is not None:
        order.update_payment_status()


@receiver(post_save, sender=PurchaseOrder)
@receiver(post_save, sender=SalesOrder)
def _refresh_payment_status_on_vat(sender, instance, created, update_fields=None, **kwargs):
    # แก้ VAT (%) ที่หัวใบ -> ยอดสุทธิเปลี่ยน (save ที่ระบุ update_fields โดยไม่มี vat_percent ไม่เกี่ยว รวมถึง save สถานะเอง)
    if created or (update_fields is not None and 'vat_percent' not in update_fields):
        return
    instance.update_payment_status()


@receiver(post_delete, sender=SalesPayment)
@receiver(post_delete, sender=PurchasePaymentLog)
def _payment_batch_on_delete(sender, instance, **kwargs):
    # ลบรายการรับ/จ่ายที่อยู่ในชุด -> ยอดรวมในสมุดบัญชีลดตาม (ลบใบสุดท้าย = ลบรายการรวม)
    if instance.batch_ref:
        rebuild_payment_batch(instance.batch_ref)


def _installment_deduct_key(inst):
    """(ลูกค้า, เดือน) ของงวด "หักจากเงินลูกค้า" — None = จ่ายแยก"""
    if inst.method == 'DEDUCT' and inst.deduct_month:
        payout = inst.payout
        customer_id = (SalesContract.objects.filter(pk=payout.contract_id).values_list('customer_id', flat=True).first()
                       if payout.contract_id else payout.customer_id)
        if customer_id:
            return (customer_id, inst.deduct_month)
    return None


@receiver(models.signals.pre_save, sender=RebatePayoutPayment)
def _installment_defaults(sender, instance, **kwargs):
    if instance.method == 'DEDUCT':
        instance.deduct_month = _as_date(instance.deduct_month).replace(day=1) if instance.deduct_month else None
        instance.paid_date, instance.bank_account_id, instance.exchange_rate = None, None, None
    else:
        instance.deduct_month = None
        instance.paid_date = instance.paid_date or datetime.date.today()
        instance.bank_account_id = instance.bank_account_id or default_bank_account_id()
    # เดือนที่เคยหัก (ย้ายเดือน / เปลี่ยนเป็นจ่ายแยก) -> คำนวณเดือนเดิมใหม่ด้วย
    instance._old_deduct = None
    if instance.pk:
        old = RebatePayoutPayment.objects.filter(pk=instance.pk).first()
        instance._old_deduct = _installment_deduct_key(old) if old else None


def sync_rebate_installment_ledger(inst):
    key = _installment_deduct_key(inst)
    if inst.batch_ref:  # อยู่ในชุดชำระทั่วไป: ยอดรวมของชุด (งวดที่ย้ายไปชำระตามกำหนด = ออกจากยอดรวม)
        rebuild_payment_batch(inst.batch_ref)
    if key:  # หักจากเงินลูกค้า: รายการ Sale Contract สร้างใน resync_factoring_month (แฟคตอริ่ง/บัญชีหลัก)
        resync_factoring_month(*key)
        return
    if inst.batch_ref:
        BankTransaction.objects.filter(rebate_installment=inst).delete()
        return
    payout = inst.payout
    period = payout.period_label
    if payout.purchase_contract_id:  # ค่าคอมฯ ตามสัญญาซื้อ = เงินออก (สกุลต่างประเทศ x ExRate ตอนจ่าย)
        values = {'amount': -inst.amount_thb, 'source_type': 'PURCHASE_COMMISSION'}
    else:  # สัญญาขาย / รายการที่สร้างเองใน A6
        values = {'amount': -round_money(inst.amount), 'source_type': 'REBATE_PAYOUT'}
    values['party'] = payout.party_name if payout.party_name != '-' else ''
    part = '' if round_money(inst.amount) >= round_money(payout.rebate_amount or 0) else ' (งวด)'
    at = f" เวลา {inst.paid_time:%H:%M}" if inst.paid_time else ''
    BankTransaction.objects.update_or_create(rebate_installment=inst, defaults={
        'bank_account_id': inst.bank_account_id, 'factoring_payment': None,
        'txn_date': inst.paid_date or payout.payout_date,
        'reference': (inst.ref or payout.ref_invoice or payout.display_name)[:100],
        # คำอธิบาย = ชื่อสัญญา ลูกค้า/ผู้จำหน่าย (ช่วงวันที่)
        'description': ' '.join(x for x in (payout.display_name, values['party'], period) if x)[:200] + part + at,
        **values,
    })


@receiver(post_save, sender=RebatePayoutPayment)
def _installment_post_save(sender, instance, **kwargs):
    sync_rebate_installment_ledger(instance)
    old = getattr(instance, '_old_deduct', None)
    if old and old != _installment_deduct_key(instance):
        resync_factoring_month(*old)
    instance.payout.refresh_status()


@receiver(models.signals.pre_delete, sender=RebatePayoutPayment)
def _installment_pre_delete(sender, instance, **kwargs):
    old = RebatePayoutPayment.objects.filter(pk=instance.pk).first()  # instance ในมืออาจเก่า
    instance._old_deduct = _installment_deduct_key(old) if old else None


@receiver(post_delete, sender=RebatePayoutPayment)
def _installment_post_delete(sender, instance, **kwargs):
    old = getattr(instance, '_old_deduct', None)
    if old:
        resync_factoring_month(*old)
    if instance.batch_ref:
        rebuild_payment_batch(instance.batch_ref)  # ลบงวด = ยอดรวมของชุดลดตาม (งวดสุดท้าย = ลบรายการรวม)
    payout = RebatePayout.objects.filter(pk=instance.payout_id).first()
    if payout:  # ลบทั้งใบ = งวด CASCADE ไปด้วย ไม่ต้องคำนวณสถานะ
        payout.refresh_status()

# ── M3. เงินกู้ ──────────────────────────────────────────────────────────────
# กรอกยอดกู้ + เงื่อนไข (วันครบกำหนดงวดแรก, จำนวนงวด, วิธีผ่อน, อัตราดอกเบี้ยหลายช่วง)
# -> ระบบสร้างตารางผ่อน (LoanInstallment) ให้เอง งวดที่ถึงกำหนดจะลงรายการเดินบัญชี (เงินออก) อัตโนมัติ
# ผ่าน run_due_loan_installments() ที่ AdvanceOrderRunnerMiddleware เรียกทุกครั้งที่เปิดหน้า Admin
def add_months(date, months, day=None):
    import calendar
    m = date.month - 1 + months
    y, m = date.year + m // 12, m % 12 + 1
    return datetime.date(y, m, min(day or date.day, calendar.monthrange(y, m)[1]))


class Loan(models.Model):
    REPAYMENT_METHODS = [
        ('ANNUITY', 'ผ่อนเท่ากันทุกงวด (เงินต้น+ดอกเบี้ย)'),
        ('EQUAL_PRINCIPAL', 'เงินต้นเท่ากันทุกงวด + ดอกเบี้ยตามยอดคงเหลือ'),
        ('FIXED_PAYMENT', 'ระบุยอดผ่อนต่องวดเอง (งวดสุดท้ายจ่ายส่วนที่เหลือ)'),
    ]
    INTEREST_METHODS = [
        ('MONTHLY', 'รายเดือน (อัตราต่อปี ÷ 12)'),
        ('DAILY', 'รายวันตามจริง (อัตราต่อปี × จำนวนวัน ÷ 365)'),
    ]
    name = models.CharField(max_length=150, verbose_name="ชื่อ/เลขที่สัญญากู้")
    lender = models.CharField(max_length=255, verbose_name="ผู้ให้กู้")
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='loans',
                                     verbose_name="สมุดบัญชี (รับเงินกู้/ตัดชำระ)")
    # รวมจาก LoanDrawdown (รับเงินต้นได้หลายครั้ง) — ระบบคำนวณเอง ดู refresh_principal()
    principal = models.DecimalField(max_digits=18, decimal_places=4, default=0, editable=False,
                                    verbose_name="เงินต้นรวม")
    loan_date = models.DateField(null=True, blank=True, editable=False, verbose_name="วันที่รับเงินต้นครั้งแรก")
    first_due_date = models.DateField(verbose_name="วันครบกำหนดงวดแรก",
                                      help_text="งวดถัดไปครบกำหนดวันเดียวกันของทุกเดือน")
    term_months = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)],
                                                   verbose_name="จำนวนงวด (เดือน)")
    repayment_method = models.CharField(max_length=20, choices=REPAYMENT_METHODS, default='ANNUITY',
                                        verbose_name="วิธีผ่อน")
    installment_amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True,
                                             verbose_name="ยอดผ่อนต่องวด",
                                             help_text="ใช้กับวิธี \"ระบุยอดผ่อนต่องวดเอง\"")
    interest_method = models.CharField(max_length=10, choices=INTEREST_METHODS, default='MONTHLY',
                                       verbose_name="วิธีคิดดอกเบี้ย")
    record_disbursement = models.BooleanField(default=True, verbose_name="บันทึกเงินต้นที่รับเข้าสมุดบัญชี",
                                              help_text="สร้างรายการเงินเข้าตามวันที่รับเงินต้นแต่ละครั้ง")
    is_active = models.BooleanField(default=True, verbose_name="ใช้งาน",
                                    help_text="ปิด = หยุดตัดชำระงวดที่ถึงกำหนดอัตโนมัติ")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")

    class Meta:
        verbose_name = "เงินกู้"
        verbose_name_plural = "M3. เงินกู้"
        ordering = ('-loan_date', '-id')

    def __str__(self):
        return f"{self.name} ({self.lender})"

    def clean(self):
        # วันครบกำหนดงวดแรก vs วันที่รับเงินต้นครั้งแรก ตรวจที่ inline รับเงินต้น (LoanDrawdownFormSet)
        if self.repayment_method == 'FIXED_PAYMENT' and not self.installment_amount:
            raise ValidationError({'installment_amount': "วิธีผ่อนนี้ต้องระบุยอดผ่อนต่องวด"})

    def refresh_principal(self):
        agg = self.drawdowns.aggregate(total=Sum('amount'), first=models.Min('draw_date'))
        self.principal, self.loan_date = agg['total'] or Decimal(0), agg['first']
        Loan.objects.filter(pk=self.pk).update(principal=self.principal, loan_date=self.loan_date)

    def is_schedule_ready(self):
        return bool(self.principal and self.term_months and self.first_due_date and self.rates.exists()
                    and (self.repayment_method != 'FIXED_PAYMENT' or self.installment_amount))

    def due_dates(self):
        return [add_months(self.first_due_date, k) for k in range(self.term_months)]

    @staticmethod
    def rate_for(due_date, due_dates, rates):
        """อัตราของงวดที่ครบกำหนด due_date = แถวที่ "เริ่มมีผล" ล่าสุดก่อนหรือตรงวันนั้น"""
        best, best_start = Decimal(0), None
        for r in rates:
            if r.from_date:
                start = r.from_date
            elif r.from_period:
                start = due_dates[min(r.from_period, len(due_dates)) - 1]
            else:
                start = datetime.date.min
            if start <= due_date and (best_start is None or start >= best_start):
                best, best_start = r.annual_rate, start
        return best

    def _period_interest(self, balance, draws_in_period, prev_date, due, rate):
        """ดอกเบี้ยงวด: ยอดยกมาต้นงวดคิดตามวิธีที่เลือก + เงินต้นที่รับระหว่างงวดคิดรายวันนับจากวันที่รับ"""
        yearly = rate / 100
        if self.interest_method == 'DAILY':
            interest = balance * yearly * Decimal((due - prev_date).days) / 365
        else:
            interest = balance * rate / 1200
        for draw_date, amount in draws_in_period:
            interest += amount * yearly * Decimal((due - draw_date).days) / 365
        return round_money(interest)

    def generate_schedule(self):
        """ลบงวดที่ยังไม่ตัดบัญชี แล้วคำนวณงวดที่เหลือใหม่จากเงินต้นคงเหลือ (งวดที่ตัดบัญชีแล้วเก็บไว้ตามเดิม)
        เงินต้นรับได้หลายครั้ง: ก้อนที่รับระหว่างงวดคิดดอกเบี้ยนับจากวันที่รับ แล้วรวมเข้าเงินต้นที่ต้องผ่อนตั้งแต่งวดนั้น"""
        self.installments.filter(bank_txn__isnull=True).delete()
        posted = list(self.installments.order_by('period_no'))
        draws = list(self.drawdowns.order_by('draw_date', 'id').values_list('draw_date', 'amount'))
        if not draws:
            return
        prev_date = posted[-1].due_date if posted else draws[0][0]
        balance = (sum((a for d, a in draws if d <= prev_date), Decimal(0))
                   - sum((i.principal_amount for i in posted), Decimal(0)))
        pending = [(d, a) for d, a in draws if d > prev_date]
        start_n = posted[-1].period_no + 1 if posted else 1
        due_dates = self.due_dates()
        rates = list(self.rates.all())
        rows = []
        for n in range(start_n, self.term_months + 1):
            due = due_dates[n - 1]
            in_period = [(d, a) for d, a in pending if d <= due]
            pending = [(d, a) for d, a in pending if d > due]
            if balance <= 0 and not in_period:
                if not pending:
                    break
                prev_date = due  # ยังไม่มีเงินต้นค้าง รอรับก้อนถัดไป
                continue
            rate = self.rate_for(due, due_dates, rates)
            interest = self._period_interest(balance, in_period, prev_date, due, rate)
            balance += sum((a for d, a in in_period), Decimal(0))
            remaining = self.term_months - n + 1
            if self.repayment_method == 'EQUAL_PRINCIPAL':
                principal = balance / remaining
            elif self.repayment_method == 'FIXED_PAYMENT':
                principal = self.installment_amount - interest
            else:
                # คิดยอดผ่อนใหม่ทุกงวดจากเงินต้นคงเหลือ -> อัตราเปลี่ยนกลางสัญญา ยอดผ่อนก็ปรับตาม
                i = rate / 1200
                payment = balance / remaining if not i else balance * i / (1 - (1 + i) ** -remaining)
                principal = payment - interest
            principal = round_money(max(principal, 0))
            if n == self.term_months or principal > balance:
                principal = balance
            balance -= principal
            rows.append(LoanInstallment(loan=self, period_no=n, due_date=due, annual_rate=rate,
                                        principal_amount=principal, interest_amount=interest,
                                        total_amount=principal + interest, balance_after=balance))
            prev_date = due
        LoanInstallment.objects.bulk_create(rows)

    def recalc_balances(self):
        """หลังแก้ยอดในตารางผ่อนเอง: เงินต้นคงเหลือแต่ละงวด = เงินต้นที่รับถึงวันครบกำหนด - เงินต้นที่ผ่อนสะสม"""
        draws = list(self.drawdowns.values_list('draw_date', 'amount'))
        repaid = Decimal(0)
        for inst in self.installments.order_by('period_no', 'due_date'):
            repaid += inst.principal_amount
            balance = sum((a for d, a in draws if d <= inst.due_date), Decimal(0)) - repaid
            if inst.balance_after != balance:
                LoanInstallment.objects.filter(pk=inst.pk).update(balance_after=balance)

    @property
    def outstanding_principal(self):
        paid = self.installments.filter(bank_txn__isnull=False).aggregate(t=Sum('principal_amount'))['t']
        return self.principal - (paid or 0)


class LoanDrawdown(models.Model):
    """รับเงินต้นเงินกู้ (รับได้หลายครั้ง) — ดอกเบี้ยของแต่ละก้อนนับจากวันที่รับ"""
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='drawdowns')
    draw_date = models.DateField(default=datetime.date.today, verbose_name="วันที่รับเงินต้น")
    amount = models.DecimalField(max_digits=18, decimal_places=4, validators=[MinValueValidator(Decimal('0.01'))],
                                 verbose_name="เงินต้นที่รับ")
    notes = models.CharField(max_length=200, blank=True, verbose_name="หมายเหตุ")

    class Meta:
        verbose_name = "รับเงินต้น"
        verbose_name_plural = "รับเงินต้น (รับได้หลายครั้ง — ดอกเบี้ยนับจากวันที่รับ)"
        ordering = ('draw_date', 'id')

    def __str__(self):
        return f"{self.loan.name} {self.draw_date:%d/%m/%Y} {self.amount:,.2f}"


def sync_drawdown_ledger(drawdown):
    loan = drawdown.loan
    if not loan.record_disbursement:
        BankTransaction.objects.filter(loan_drawdown=drawdown).delete()
        return
    BankTransaction.objects.update_or_create(loan_drawdown=drawdown, defaults={
        'bank_account_id': loan.bank_account_id,
        'txn_date': drawdown.draw_date,
        'amount': drawdown.amount,
        'source_type': 'LOAN_DISBURSE',
        'reference': loan.name[:100],
        'party': loan.lender,
        'description': f"รับเงินต้นเงินกู้ {loan.name}{': ' + drawdown.notes if drawdown.notes else ''}"[:255],
    })


@receiver(post_save, sender=LoanDrawdown)
def _drawdown_sync_ledger(sender, instance, **kwargs):
    sync_drawdown_ledger(instance)


class LoanRate(models.Model):
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='rates')
    from_period = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="เริ่มงวดที่",
                                                   help_text="เว้นว่างทั้งสองช่อง = ตั้งแต่งวดแรก")
    from_date = models.DateField(null=True, blank=True, verbose_name="หรือ เริ่มวันที่")
    annual_rate = models.DecimalField(max_digits=8, decimal_places=4, validators=[MinValueValidator(0)],
                                      verbose_name="ดอกเบี้ย % ต่อปี")

    class Meta:
        verbose_name = "อัตราดอกเบี้ย"
        verbose_name_plural = "อัตราดอกเบี้ย (กำหนดได้หลายช่วง ตามงวดหรือวันที่)"
        ordering = ('from_period', 'from_date', 'id')

    def clean(self):
        if self.from_period and self.from_date:
            raise ValidationError("ระบุ \"เริ่มงวดที่\" หรือ \"เริ่มวันที่\" อย่างใดอย่างหนึ่ง")

    def __str__(self):
        return f"{self.annual_rate}%"


class LoanInstallment(models.Model):
    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='installments')
    period_no = models.PositiveSmallIntegerField(verbose_name="งวดที่")
    due_date = models.DateField(db_index=True, verbose_name="วันครบกำหนด")
    annual_rate = models.DecimalField(max_digits=8, decimal_places=4, default=0, verbose_name="ดอกเบี้ย %")
    principal_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0, verbose_name="เงินต้น")
    interest_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0, verbose_name="ดอกเบี้ย")
    total_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0, verbose_name="ยอดชำระ")
    balance_after = models.DecimalField(max_digits=18, decimal_places=4, default=0, verbose_name="เงินต้นคงเหลือ")

    class Meta:
        verbose_name = "งวดผ่อนชำระ"
        verbose_name_plural = "ตารางผ่อนชำระ"
        ordering = ('period_no', 'due_date')

    def __str__(self):
        return f"{self.loan.name} งวดที่ {self.period_no}"

    def save(self, *args, **kwargs):
        self.total_amount = (self.principal_amount or 0) + (self.interest_amount or 0)
        super().save(*args, **kwargs)

    @property
    def is_posted(self):
        return hasattr(self, 'bank_txn')

    def ledger_values(self):
        loan = self.loan
        return {
            'bank_account_id': loan.bank_account_id,
            'txn_date': self.due_date,
            'amount': -self.total_amount,
            'source_type': 'LOAN_PAYMENT',
            'reference': loan.name[:100],
            'party': loan.lender,
            'description': f"ผ่อนเงินกู้ งวดที่ {self.period_no} (ต้น {self.principal_amount:,.2f} "
                           f"ดอก {self.interest_amount:,.2f})",
        }


@receiver(post_save, sender=LoanInstallment)
def _loan_installment_sync_ledger(sender, instance, created, **kwargs):
    # แก้ยอด/วันที่ของงวดที่ตัดบัญชีไปแล้ว -> รายการเดินบัญชีตาม (งวดใหม่รอ run_due_loan_installments)
    if not created:
        BankTransaction.objects.filter(loan_installment=instance).update(**instance.ledger_values())


@receiver(post_save, sender=Loan)
def _loan_sync_ledger(sender, instance, **kwargs):
    # เปลี่ยนสมุดบัญชี/ชื่อ/ติ๊กบันทึกเงินต้น -> รายการรับเงินต้นทุกครั้งตาม
    for drawdown in instance.drawdowns.all():
        sync_drawdown_ledger(drawdown)
    BankTransaction.objects.filter(loan_installment__loan=instance).update(
        bank_account_id=instance.bank_account_id, reference=instance.name[:100], party=instance.lender)


def run_due_loan_installments():
    """งวดผ่อนที่ถึงกำหนดแล้วแต่ยังไม่ตัดบัญชี -> สร้างรายการเดินบัญชี (เงินออก) — เรียกจาก middleware"""
    from django.db import IntegrityError, transaction
    today = datetime.date.today()
    due = (LoanInstallment.objects
           .filter(due_date__lte=today, bank_txn__isnull=True, loan__is_active=True)
           .select_related('loan'))
    for inst in due:
        try:
            with transaction.atomic():
                BankTransaction.objects.create(loan_installment=inst, **inst.ledger_values())
        except IntegrityError:
            pass  # request คู่ขนานตัดงวดนี้ไปแล้ว (OneToOne กันซ้ำ)


# ── แฟคตอริ่ง ──────────────────────────────────────────────────────────────
# action "ขายแฟคตอริ่ง" (S2/A4) สร้าง SalesPayment 2 แถวเข้าบัญชีแฟคตอริ่งของลูกค้า:
#   ADVANCE   = ยอดค้างรับ × % เบิกล่วงหน้า   วันที่ = วันเงินเบิกเข้าที่เลือกตอนกด action (ค่าเริ่มต้น = วันทำการถัดไป)
#   REMAINDER = ส่วนที่เหลือ                  วันที่ = วันที่ลูกค้าจ่ายตามปกติ (วันกำหนดรับเงิน) + settle_business_days วันทำการ
# แล้ว sync_factoring_settlement() สร้างแถวในสมุด (source FACTORING) ให้เงินวิ่งต่อไปบัญชีที่ผูก:
#   ADVANCE:   แฟคตอริ่ง -A  /  บัญชีที่ผูก +A (หักค่าธรรมเนียม และดอกเบี้ยถ้าบัญชีตั้ง "หักดอกเบี้ยทันที")
#   REMAINDER: ลูกค้าโอน 100% เข้าแฟคตอริ่ง -> แฟคตอริ่งหักยอดเบิก, ดอกเบี้ยถ้า "หักภายหลัง" (A × % × วัน ÷ 365)
#              และ DC/Rebate เต็มจำนวนที่ผู้ใช้เลือก "หักรอบเดือน" เดียวกับเดือนที่ลูกค้าจ่าย (A5, ไม่ผูกกับ SO)
#              เหลือเท่าไรโอนเข้าบัญชีที่ผูก ถ้าไม่เหลือ/ติดลบ: ไม่สร้างรายการโอน ยอดติดลบค้างในบัญชีแฟคตอริ่ง
#              ให้ผู้ใช้โอนชดเชยเองจากหน้า M2 — ทั้งหมดคำนวณใหม่ต่อ "ลูกค้า + เดือน" ที่ resync_factoring_month()
def add_business_days(date, days):
    # 0 วัน = วันเดียวกัน แต่ถ้าตรงวันหยุด (เสาร์-อาทิตย์, 31 ธ.ค., 1 ม.ค.) เลื่อนเป็นวันทำการถัดไป
    if days <= 0:
        return next_business_day_on_or_after(date)
    while days > 0:
        date += datetime.timedelta(days=1)
        if is_business_day(date):
            days -= 1
    return date


def factoring_customer_paid_date(order):
    """วันที่ลูกค้าจ่าย = วันกำหนดรับเงินล่าสุดของการส่งของ (คิดจากวันตัดรอบบัญชี + เครดิต)"""
    due = (order.delivery_logs.filter(credit_note_item__isnull=True, payment_due_date__isnull=False)
           .order_by('-payment_due_date').values_list('payment_due_date', flat=True).first())
    if due:
        return due
    term = order.customer.payment_term if order.customer_id else 0
    return order.order_date + datetime.timedelta(days=term or 0)


def factoring_blocker(order, receipt=None):
    """ข้อความถ้าขายแฟคตอริ่ง/รับเงินซ้ำไม่ได้ (None = ทำได้)
    - ขายทั้ง SO แล้ว (แถวแฟคตอริ่งที่ไม่ผูกใบ IV) -> ทุกใบของ SO ถือว่าขายแล้ว
    - ขายราย IV แล้ว (แถวแฟคตอริ่งผูกใบนั้น) -> เฉพาะใบนั้น"""
    rows = SalesPayment.objects.filter(order=order).exclude(factoring_role='')
    if rows.filter(receipt__isnull=True).exists():
        return "ขายแฟคตอริ่งทั้งใบสั่งขายไปแล้ว"
    if receipt is not None and rows.filter(receipt=receipt).exists():
        return "ขายแฟคตอริ่งไปแล้ว"
    return None


def subtract_business_days(date, days):
    """ถอยหลัง `days` วันทำการ (ข้ามวันหยุด) — กลับด้านของ add_business_days"""
    while days > 0:
        date -= datetime.timedelta(days=1)
        if is_business_day(date):
            days -= 1
    return date


def next_business_day(today=None):
    """พรุ่งนี้ ถ้าตรงวันหยุดเลื่อนเป็นวันทำการถัดไป — ค่าเริ่มต้นของวันเงินเบิกแฟคตอริ่งเข้า"""
    return add_business_days(today or timezone.localdate(), 1)


def factoring_preview_amount(order, receipt=None):
    """ยอดที่จะขายแฟคตอริ่ง — แฟคตอริ่งรับซื้อยอดเต็มของใบเสมอ (ไม่หักใบลดหนี้ — ลูกค้าหักเองตอนโอน
    แล้วแฟคตอริ่งหักจากส่วนที่เหลือตามเดือนที่เลือกไว้ที่ใบลดหนี้) หักเฉพาะเงินที่รับมาแล้ว
    ทั้ง SO = ยอดสุทธิ SO - ที่รับแล้ว / ราย IV = ยอดค้างของใบ + ใบลดหนี้ของใบ"""
    if receipt is None:
        return round_money(order.balance_due + order.credited_total)
    state = receipt_payment_states([order.pk]).get(receipt.pk)
    if not state or state[0] in ('PAID', 'SETTLED'):
        return Decimal(0)
    credited = CreditNote.objects.filter(receipt=receipt).aggregate(t=Sum('grand_total'))['t'] or Decimal(0)
    return round_money(state[1] + credited)


def factoring_paid_date(order, receipt=None):
    """วันที่ลูกค้าจ่าย (จบการคิดดอกเบี้ย) — ราย IV = วันครบกำหนดของใบ / ทั้ง SO = วันกำหนดรับเงินล่าสุด"""
    if receipt is not None and receipt.due_date:
        return receipt.due_date
    return factoring_customer_paid_date(order)


def factoring_due_of(remainder):
    """วันครบกำหนดตอนขาย (แถวเก่าที่ไม่มี = วันลูกค้าจ่าย)"""
    return remainder.factoring_due_date or remainder.factoring_customer_paid_date


def factoring_interest_adjustment(advance, remainder):
    """หักดอกเบี้ยทันที: ลูกค้าจ่ายจริงต่างจากวันครบกำหนด -> (+ เก็บเพิ่ม / - ส่งคืน, จำนวนวัน จ่ายจริง - ครบกำหนด)"""
    due, paid = factoring_due_of(remainder), remainder.factoring_customer_paid_date
    if not advance or not due or not paid or due == paid:
        return Decimal(0), 0
    days = (_as_date(paid) - _as_date(due)).days
    amount, _ = factoring_interest_amount(advance.amount, remainder.factoring_rate,
                                          min(due, paid), max(due, paid))
    return (amount if days > 0 else -amount), days


def factoring_interest_amount(advance, rate, advance_date, paid_date):
    """ดอกเบี้ยแฟคตอริ่ง (ค่าโอนสิทธิเรียกร้อง) = ยอดเบิก × %/ปี × วัน(วันเงินเบิกเข้า -> วันลูกค้าจ่าย) ÷ 365"""
    if not advance or not rate or not advance_date or not paid_date:
        return Decimal(0), 0
    days = max((_as_date(paid_date) - _as_date(advance_date)).days, 0)
    return round_money(Decimal(advance) * rate / 100 * days / 365), days


def create_factoring_payments(order, receipt=None, advance_date=None):
    """ขายแฟคตอริ่งทั้ง SO (receipt=None: S2/A4) หรือเฉพาะใบ IV ที่เลือก (A1/A2) — คืน (สร้างแล้วหรือไม่, ข้อความ)
    ราย IV: ยอด = ยอดค้างของใบนั้น, วันลูกค้าจ่าย = วันครบกำหนดของใบ, แถวรับเงินผูกใบ + เลข IV ในหมายเหตุ"""
    from django.db import transaction
    with transaction.atomic():
        # ล็อกใบสั่งขายไว้จนจบ: กดยืนยันซ้ำ/ส่งฟอร์มซ้อนกัน (เน็ตช้า) -> คำขอที่ 2 รอ แล้วเห็นว่าขายไปแล้ว ไม่สร้างซ้ำ
        SalesOrder.objects.select_for_update().filter(pk=order.pk).exists()
        return _create_factoring_payments(order, receipt, advance_date)


def create_factoring_payments_bulk(pairs, advance_date=None):
    """ขายแฟคตอริ่งหลายใบพร้อมกัน — สร้างแถวทุกใบก่อน (ปิด signal รายแถว) แล้วคำนวณค่าธรรมเนียม/ดอกเบี้ย/ยอดโอน
    ครั้งเดียวตอนจบ (ทีละใบผ่าน signal = คำนวณใหม่ทั้งระบบทุกแถว ช้าจน timeout) — คืน [(order, receipt, ok, msg)]"""
    from django.db import transaction
    results, created = [], []
    with transaction.atomic():
        _factoring_bulk.active, _factoring_bulk.rebuild = True, False
        try:
            for order, receipt in pairs:
                SalesOrder.objects.select_for_update().filter(pk=order.pk).exists()
                ok, msg = _create_factoring_payments(order, receipt, advance_date)
                results.append((order, receipt, ok, msg))
                if ok:
                    created.append((order.pk, receipt.pk if receipt is not None else None))
            if created:
                q = models.Q(pk__in=[])
                for order_id, receipt_id in created:
                    q |= models.Q(order_id=order_id, receipt_id=receipt_id)
                rows = list(SalesPayment.objects.exclude(factoring_role='').filter(q).select_related('order'))
                batches = {(p.bank_account_id, _as_date(p.payment_date), p.order.customer_id)
                           for p in rows if p.factoring_role == 'ADVANCE' and p.bank_account_id}
                months = {(p.order.customer_id, _month_of(p.factoring_customer_paid_date))
                          for p in rows if p.factoring_role == 'REMAINDER'}
                sync_factoring_advance(0, batches)
                for customer_id, month in sorted(months, key=lambda x: (x[0] or 0, x[1] or datetime.date.min)):
                    resync_factoring_month(customer_id, month)
        finally:
            _factoring_bulk.active = False
        if created:
            _rebuild_factoring_transfers()
    return results


def _create_factoring_payments(order, receipt, advance_date):
    customer = order.customer
    account = customer.receiving_account if customer else None
    label = receipt.receipt_number if receipt is not None else order.so_number
    if not account or account.account_type != 'FACTORING' or not account.linked_account_id:
        return False, f"{label}: บัญชีรับโอนของลูกค้าไม่ใช่บัญชีแฟคตอริ่ง (หรือบัญชียังไม่ผูกบัญชีรับเงินโอน)"
    if receipt is None:
        if order.payments.filter(factoring_role__gt='', receipt__isnull=True).exists():
            return False, f"{label}: ขายแฟคตอริ่งไปแล้ว"
        balance = factoring_preview_amount(order)
    else:
        blocker = factoring_blocker(order, receipt)
        if blocker:
            return False, f"{label}: {blocker}"
        if receipt.is_cancelled:
            return False, f"{label}: ใบถูกยกเลิก"
        balance = factoring_preview_amount(order, receipt)
    if balance <= 0:
        return False, f"{label}: ไม่มียอดค้างรับ"
    pct = account.advance_percent or Decimal(0)
    advance = round_money(balance * pct / 100)
    # วันเงินเบิกเข้า = ที่ผู้ใช้เลือกในหน้ายืนยันของ action (ไม่ระบุ = วันทำการถัดไป)
    advance_date = advance_date or next_business_day()
    paid_date = max(factoring_paid_date(order, receipt), advance_date)
    prefix = f"{receipt.receipt_number} " if receipt is not None else ""
    fee_pct = account.factoring_fee_percent or Decimal(0)
    fee_note = f" หักค่าธรรมเนียม {fee_pct.normalize():f}%" if fee_pct else ""
    SalesPayment.objects.create(
        order=order, receipt=receipt, amount=advance, payment_date=advance_date, bank_account=account,
        factoring_role='ADVANCE', factoring_fee_percent=fee_pct,
        factoring_interest_upfront=account.factoring_interest_timing != 'LATER',
        remark=f"{prefix}แฟคตอริ่ง เบิกล่วงหน้า {pct.normalize():f}%{fee_note}")
    SalesPayment.objects.create(
        order=order, receipt=receipt, amount=balance - advance, bank_account=account, factoring_role='REMAINDER',
        payment_date=add_business_days(paid_date, account.settle_business_days or 0),
        factoring_customer_paid_date=paid_date, factoring_due_date=paid_date,
        factoring_rate=account.factoring_interest_rate or 0,
        remark=f"{prefix}แฟคตอริ่ง ส่วนที่เหลือ (ลูกค้าจ่าย {paid_date:%d/%m/%Y})")
    return True, ''


def _factoring_ref(p):
    # อ้างอิงเลข IV (ขายราย IV) — สมุดบัญชีแฟคตอริ่งเรียงรายการตามเลข IV ในวันเดียวกัน
    return (p.receipt.receipt_number if p.receipt_id else '') or p.order.so_number or ''


def _factoring_doc_ref(p):
    """เลขที่แสดงในเอกสารรับซื้อหนี้/ชำระหนี้: ใบ IV — ขายทั้ง SO = ทุก IV ของ SO (ยังไม่ออก IV = เลข SO)"""
    if p.receipt_id:
        return p.receipt.receipt_number or p.order.so_number or ''
    ivs = [n for n in p.order.receipts.filter(is_cancelled=False).order_by('shipped_date', 'id')
           .values_list('receipt_number', flat=True) if n]
    return ', '.join(ivs) or p.order.so_number or ''


def _factoring_base(p):
    return {'txn_date': p.payment_date, 'source_type': 'FACTORING', 'factoring_payment': p,
            'reference': _factoring_ref(p),
            'party': p.order.customer.company_name if p.order.customer_id else ''}


def _factoring_transfer(fx, p, net, label):
    # ฝั่งบัญชีแฟคตอริ่ง: แยกราย IV / ฝั่งบัญชีที่ผูก: รวมวันละรายการ (rebuild_factoring_transfers) เหมือนสมุดจริง
    BankTransaction.objects.create(bank_account=fx, amount=-net, **_factoring_base(p),
                                   description=f"โอนเข้า {fx.linked_account.name}: {label}"[:255])
    SalesPayment.objects.filter(pk=p.pk).update(factoring_net=net)


# ยกเลิกขายแฟคตอริ่งทีละหลายใบ: ปิด signal รายแถว (คำนวณใหม่ทั้งระบบทุกแถว = ช้าจน timeout) แล้วคำนวณครั้งเดียวตอนจบ
_factoring_bulk = threading.local()


def _in_factoring_bulk():
    return getattr(_factoring_bulk, 'active', False)


def rebuild_factoring_transfers():
    if _in_factoring_bulk():
        _factoring_bulk.rebuild = True
        return
    _rebuild_factoring_transfers()


def _rebuild_factoring_transfers():
    """ฝั่งบัญชีที่ผูก (เช่น SCB): รับโอนจากแฟคตอริ่ง 1 รายการต่อวัน (ในสมุดบัญชีจริงขึ้นก้อนเดียว ไม่แยกตาม IV)
    ยอด = ผลรวม factoring_net ของแถวรับเงินในบัญชีแฟคตอริ่งที่ผูกบัญชีนี้ วันนั้น
    แก้แถวเดิมเฉพาะวันที่ยอดเปลี่ยน (เลขแถวคงเดิม) วันที่ไม่มียอดแล้วลบทิ้ง"""
    from django.db.models import Count, Max, Min
    groups = (SalesPayment.objects.exclude(factoring_net=0)
              .filter(bank_account__account_type='FACTORING', bank_account__linked_account__isnull=False)
              .values('bank_account__linked_account_id', 'payment_date').order_by()
              .annotate(total=Sum('factoring_net'), n=Count('id'),
                        customers=Count('order__customer', distinct=True), name=Max('order__customer__company_name'),
                        fx_first=Min('bank_account__name'), fx_last=Max('bank_account__name')))
    fx_ids = set(BankAccount.objects.filter(account_type='FACTORING').values_list('id', flat=True))
    existing = {}
    for t in BankTransaction.objects.filter(source_type='FACTORING', factoring_payment__isnull=True,
                                            transfer_peer__isnull=True, factoring_charge='').order_by('id'):
        key = (t.bank_account_id, t.txn_date)
        if t.bank_account_id in fx_ids or key in existing:
            t.delete()  # แถวรวมฝั่งแฟคตอริ่งแบบเดิม / แถวรวมซ้ำวันเดียวกัน
        else:
            existing[key] = t
    # ภาษีหัก ณ ที่จ่ายที่แฟคตอริ่งบวกคืนในเอกสารรับซื้อหนี้ -> รวมในยอดรับโอนวันนั้น (ไม่ผ่านสมุดแฟคตอริ่ง:
    # เป็นเงินที่เราได้เพิ่ม ส่วนหนี้กับแฟคตอริ่งยังเท่ายอดเบิก)
    wht = factoring_wht_by_day()
    groups = list(groups)
    seen = {(g['bank_account__linked_account_id'], _as_date(g['payment_date'])) for g in groups}
    for (linked_id, day), amount in wht.items():
        if (linked_id, day) not in seen:
            groups.append({'bank_account__linked_account_id': linked_id, 'payment_date': day, 'total': 0, 'n': 0,
                           'customers': 0, 'name': '', 'fx_first': '', 'fx_last': ''})
    for g in groups:
        day = _as_date(g['payment_date'])
        tax = wht.get((g['bank_account__linked_account_id'], day), Decimal(0))
        net = round_money(g['total']) + tax
        if not net:
            continue
        fx_name = g['fx_first'] if g['fx_first'] == g['fx_last'] else f"{g['fx_first']}, {g['fx_last']}"
        fields = {'amount': net, 'party': g['name'] if g['customers'] == 1 else '',
                  'description': (f"รับโอนจากแฟคตอริ่ง {fx_name}: แฟคตอริ่ง {g['n']} รายการ"
                                  + (f" (รวมภาษีหัก ณ ที่จ่ายคืน {tax:,.2f})" if tax else ''))[:255]}
        row = existing.pop((g['bank_account__linked_account_id'], day), None)
        if row is None:
            BankTransaction.objects.create(bank_account_id=g['bank_account__linked_account_id'], txn_date=day,
                                           source_type='FACTORING', **fields)
        elif any(getattr(row, k) != v for k, v in fields.items()):
            BankTransaction.objects.filter(pk=row.pk).update(**fields)
            resync_txn_charges([row.pk])
    for row in existing.values():
        row.delete()
    rebuild_factoring_charges()


def factoring_doc_wht(account, day):
    """ภาษีหัก ณ ที่จ่ายที่แฟคตอริ่งบวกคืนในเอกสารรับซื้อหนี้นี้ (ใส่จาก action หรือกรอกเองในหน้าเอกสาร)"""
    adj = FactoringDocAdjustment.objects.filter(bank_account=account, doc_date=day).first()
    return round_money(adj.wht_amount) if adj is not None and adj.wht_amount is not None else Decimal(0)


def factoring_wht_pending(account):
    """ภาษีหัก ณ ที่จ่ายที่ยังค้างคืน: เอกสารรับซื้อหนี้ที่ยังไม่ถูกเคลียร์ — (ค่าโอนสิทธิ + ค่าธรรมเนียม) × % ของบัญชี
    คืน [{'date', 'charges', 'wht'}] เก่า -> ใหม่"""
    cleared = set(FactoringDocAdjustment.objects.filter(bank_account=account, wht_cleared_by__isnull=False)
                  .values_list('doc_date', flat=True))
    pct = account.factoring_wht_percent or Decimal(0)
    rows = []
    for g in (SalesPayment.objects.filter(bank_account=account, factoring_role='ADVANCE')
              .values('payment_date').order_by('payment_date')
              .annotate(fee=Sum('factoring_fee'), interest=Sum('factoring_interest'))):
        day = _as_date(g['payment_date'])
        if day in cleared:
            continue
        charges = round_money((g['fee'] or 0) + (g['interest'] or 0))
        rows.append({'date': day, 'charges': charges, 'wht': round_money(charges * pct / 100)})
    return rows


def apply_factoring_wht(account, target_day):
    """ใส่ภาษีค้างทั้งหมดเข้าเอกสาร target_day (บวกเพิ่มจากที่มี) แล้วเคลียร์เอกสารที่ค้าง -> ยอดรับโอนคำนวณใหม่
    คืน (ยอดที่ใส่, จำนวนเอกสารที่เคลียร์)"""
    from django.db import transaction
    pending = factoring_wht_pending(account)
    total = sum((r['wht'] for r in pending), Decimal(0))
    if total <= 0:
        return Decimal(0), 0
    with transaction.atomic():
        target, _ = FactoringDocAdjustment.objects.get_or_create(bank_account=account, doc_date=target_day)
        target.wht_amount = (target.wht_amount or 0) + total
        target.save(update_fields=['wht_amount'])
        for r in pending:
            adj, _ = FactoringDocAdjustment.objects.get_or_create(bank_account=account, doc_date=r['date'])
            FactoringDocAdjustment.objects.filter(pk=adj.pk).update(wht_cleared_by=target)
        rebuild_factoring_transfers()
    return total, len(pending)


def _factoring_day_wht_base(account, day):
    """ภาษีหัก ณ ที่จ่ายของเอกสารรับซื้อหนี้วันนั้น ตามสูตรเดียวกับ factoring_wht_pending"""
    g = (SalesPayment.objects.filter(bank_account=account, factoring_role='ADVANCE', payment_date=day)
         .aggregate(fee=Sum('factoring_fee'), interest=Sum('factoring_interest')))
    charges = round_money((g['fee'] or 0) + (g['interest'] or 0))
    return round_money(charges * (account.factoring_wht_percent or Decimal(0)) / 100)


def factoring_sales_of_txns(txns):
    """รายการเดินบัญชี (M2) ที่เลือก -> การขายแฟคตอริ่ง (ฝั่งรับซื้อหนี้) ที่อยู่เบื้องหลัง
    คืน (keys {(order_id, receipt_id)}, rejected [(แถว, เหตุผล)]) — receipt_id=None = ขายทั้ง SO
    นับเฉพาะแถวฝั่งรับซื้อหนี้ (วันเงินเบิกเข้า): เบิกล่วงหน้า / ค่าธรรมเนียม / ดอกเบี้ยหักทันที / รับโอนวันเงินเบิกเข้า
    แถวฝั่งชำระหนี้ (ส่วนที่เหลือที่แฟคตอริ่งจ่ายคืนตอนครบกำหนด, ค่าโอนสิทธิส่งคืน) และแถวที่ไม่ใช่แฟคตอริ่ง -> rejected
    แถวรวมรายวันที่มีทั้งขายและชำระหนี้วันเดียวกัน -> เอาเฉพาะใบที่ขายวันนั้น"""
    advances = SalesPayment.objects.filter(factoring_role='ADVANCE')
    keys, rejected = set(), []
    for t in txns:
        row = t.charge_parent if t.charge_parent_id else t
        if row.source_type != 'FACTORING':
            rejected.append((t, "ไม่ใช่รายการแฟคตอริ่ง"))
            continue
        if row.factoring_payment_id:
            role = row.factoring_payment.factoring_role
            if role == 'REMAINDER':
                rejected.append((t, "ส่วนที่เหลือที่แฟคตอริ่งจ่ายคืนตอนครบกำหนด (ไม่ใช่รายการขาย)"))
                continue
            if role != 'ADVANCE':
                rejected.append((t, "รับเงินปกติผ่านบัญชีแฟคตอริ่ง (ไม่ได้ขายแฟคตอริ่ง)"))
                continue
            rows = advances.filter(pk=row.factoring_payment_id)
        elif row.factoring_charge == 'REFUND':
            rejected.append((t, "ค่าโอนสิทธิส่งคืนตอนชำระหนี้ (ไม่ใช่รายการขาย)"))
            continue
        elif row.factoring_charge:
            cond = {'factoring_fee__gt': 0} if row.factoring_charge == 'FEE' else {'factoring_interest__gt': 0}
            rows = advances.filter(bank_account_id=row.bank_account_id, payment_date=row.txn_date, **cond)
        elif row.is_factoring_transfer:
            rows = advances.filter(bank_account__account_type='FACTORING',
                                   bank_account__linked_account_id=row.bank_account_id,
                                   payment_date=row.txn_date).exclude(factoring_net=0)
        else:
            rows = advances.none()
        found = set(rows.values_list('order_id', 'receipt_id'))
        if not found:
            rejected.append((t, "รายการชำระหนี้/ดอกเบี้ยตอนครบกำหนด ไม่มีการขายแฟคตอริ่งวันนั้น"))
            continue
        keys |= found
    return keys, rejected


def factoring_sale_rows(keys):
    """แถวรับเงินแฟคตอริ่ง (เบิก + ส่วนที่เหลือ) ของการขายที่ระบุ"""
    q = models.Q(pk__in=[])
    for order_id, receipt_id in keys:
        q |= models.Q(order_id=order_id, receipt_id=receipt_id)
    return SalesPayment.objects.exclude(factoring_role='').filter(q)


def cancel_factoring_sales(keys):
    """ยกเลิกการขายแฟคตอริ่ง = ลบแถวเบิกล่วงหน้า + ส่วนที่เหลือ แล้วคำนวณใหม่ครั้งเดียว (ไม่ใช่ทีละแถวผ่าน signal):
    ค่าธรรมเนียม (ขั้นต่ำของ Batch) / ดอกเบี้ย ของใบอื่นใน Batch เดียวกัน, รอบเดือนหัก DC-Rebate ของส่วนที่เหลือ,
    สถานะ SO, รายการในสมุดแฟคตอริ่ง, รับโอนรายวันในบัญชีที่ผูก (+ ค่าธรรมเนียมโอน/ค่าอื่นๆ ที่กรอกไว้ ถ้าวันนั้นไม่เหลือยอด)
    ภาษีหัก ณ ที่จ่ายที่กรอก/เคลียร์ไว้ในเอกสารรับซื้อหนี้: เอกสารที่ไม่เหลือการขาย -> ลบทิ้ง,
    ภาษีส่วนที่ยกเลิกที่เคยบวกเข้าเอกสารอื่นแล้ว -> หักออกจากเอกสารนั้น — คืน จำนวนการขายที่ยกเลิก"""
    from django.db import transaction
    with transaction.atomic():
        rows = list(factoring_sale_rows(keys).select_related('bank_account', 'order').order_by('id'))
        if not rows:
            return 0
        docs = {(p.bank_account, _as_date(p.payment_date)) for p in rows
                if p.factoring_role == 'ADVANCE' and p.bank_account_id}
        before = {(a.pk, day): _factoring_day_wht_base(a, day) for a, day in docs}
        cancelled = {(p.order_id, p.receipt_id) for p in rows}
        order_ids = {p.order_id for p in rows}
        batches = {(p.bank_account_id, _as_date(p.payment_date), p.order.customer_id)
                   for p in rows if p.factoring_role == 'ADVANCE' and p.bank_account_id}
        months = {(p.order.customer_id, _month_of(p.factoring_customer_paid_date))
                  for p in rows if p.factoring_role == 'REMAINDER'}
        _factoring_bulk.active, _factoring_bulk.rebuild = True, False
        try:
            SalesPayment.objects.filter(pk__in=[p.pk for p in rows]).delete()
            sync_factoring_advance(0, batches)  # ใบที่เหลือใน Batch เดิม: ค่าธรรมเนียม/ดอกเบี้ย/ยอดโอนเบิก
            for customer_id, month in sorted(months, key=lambda x: (x[0] or 0, x[1] or datetime.date.min)):
                resync_factoring_month(customer_id, month)
            for order in SalesOrder.objects.filter(pk__in=order_ids):
                order.update_payment_status()
        finally:
            _factoring_bulk.active = False
        for account, day in docs:
            adj = FactoringDocAdjustment.objects.filter(bank_account=account, doc_date=day).first()
            if adj is None:
                continue
            still = SalesPayment.objects.filter(bank_account=account, factoring_role='ADVANCE',
                                                payment_date=day).exists()
            removed = before[(account.pk, day)] - (_factoring_day_wht_base(account, day) if still else Decimal(0))
            target = adj.wht_cleared_by
            if target is not None and target.pk != adj.pk and removed > 0:
                target.wht_amount = max((target.wht_amount or Decimal(0)) - removed, Decimal(0))
                target.save(update_fields=['wht_amount'])
            if not still:
                adj.delete()  # เอกสารที่เคลียร์เข้าเอกสารนี้ -> กลับเป็นภาษีค้าง (SET_NULL)
            elif target is not None and target.pk == adj.pk and removed > 0 and adj.wht_amount:
                adj.wht_amount = max(adj.wht_amount - removed, Decimal(0))
                adj.save(update_fields=['wht_amount'])
        _rebuild_factoring_transfers()
    return len(cancelled)


def factoring_wht_by_day():
    """{(บัญชีที่ผูก, วันเงินเบิก): ภาษีหัก ณ ที่จ่ายที่แฟคตอริ่งคืน} ทุกบัญชีแฟคตอริ่ง"""
    accounts = {a.pk: a for a in BankAccount.objects.filter(account_type='FACTORING', linked_account__isnull=False)}
    result = {}
    for g in (SalesPayment.objects.filter(factoring_role='ADVANCE', bank_account_id__in=list(accounts))
              .values('bank_account_id', 'payment_date').order_by()
              .annotate(fee=Sum('factoring_fee'), interest=Sum('factoring_interest'))):
        account, day = accounts[g['bank_account_id']], _as_date(g['payment_date'])
        tax = factoring_doc_wht(account, day)
        if tax:
            key = (account.linked_account_id, day)
            result[key] = result.get(key, Decimal(0)) + tax
    return result


def rebuild_factoring_charges():
    """สมุดบัญชีแฟคตอริ่ง: ค่าธรรมเนียม / ดอกเบี้ย รวมเป็นก้อนเดียวต่อบัญชีต่อวัน (เหมือนเอกสารของแฟคตอริ่ง)
    ยอดมาจาก SalesPayment.factoring_fee / factoring_interest — แก้แถวเดิมเฉพาะที่ยอดเปลี่ยน วันที่ไม่มียอดแล้วลบทิ้ง"""
    from django.db.models import Count, Max
    existing = {}
    for t in BankTransaction.objects.filter(source_type='FACTORING').exclude(factoring_charge='').order_by('id'):
        key = (t.factoring_charge, t.bank_account_id, t.txn_date)
        if key in existing:
            t.delete()
        else:
            existing[key] = t
    labels = {'FEE': ("ค่าธรรมเนียม", "ค่าธรรมเนียมแฟคตอริ่ง"),
              'INTEREST': ("ดอกเบี้ย", "ดอกเบี้ยแฟคตอริ่ง (ค่าโอนสิทธิเรียกร้อง)"),
              'REFUND': ("ค่าโอนสิทธิส่งคืน", "ค่าโอนสิทธิส่งคืน (ลูกค้าจ่ายก่อนกำหนด)")}
    for kind, field, cond in (('FEE', 'factoring_fee', {'factoring_fee__gt': 0}),
                              ('INTEREST', 'factoring_interest', {'factoring_interest__gt': 0}),
                              ('REFUND', 'factoring_interest', {'factoring_interest__lt': 0})):
        groups = (SalesPayment.objects.filter(**cond).filter(bank_account__account_type='FACTORING')
                  .values('bank_account_id', 'payment_date').order_by()
                  .annotate(total=Sum(field), n=Count('id'), customers=Count('order__customer', distinct=True),
                            name=Max('order__customer__company_name')))
        for g in groups:
            total = round_money(g['total'])
            if not total:
                continue
            day = _as_date(g['payment_date'])
            reference, label = labels[kind]
            fields = {'amount': -total, 'party': g['name'] if g['customers'] == 1 else '', 'reference': reference,
                      'description': f"{label} {g['n']} รายการ"[:255]}
            row = existing.pop((kind, g['bank_account_id'], day), None)
            if row is None:
                BankTransaction.objects.create(bank_account_id=g['bank_account_id'], txn_date=day,
                                               source_type='FACTORING', factoring_charge=kind, **fields)
            elif any(getattr(row, k) != v for k, v in fields.items()):
                BankTransaction.objects.filter(pk=row.pk).update(**fields)
    for row in existing.values():
        row.delete()


def factoring_document_rows(account, day=None):
    """เอกสารรับซื้อหนี้ (หน้า "รายการเอกสาร" ของ M1): 1 บรรทัดต่อแถวเบิกล่วงหน้า (ใบ IV หรือ SO)"""
    qs = SalesPayment.objects.filter(bank_account=account, factoring_role='ADVANCE')
    if day is not None:
        qs = qs.filter(payment_date=day)
    advances = list(qs.select_related('order__customer', 'receipt').order_by('payment_date', 'id'))
    remainders = {}
    for r in SalesPayment.objects.filter(order_id__in={a.order_id for a in advances}, factoring_role='REMAINDER'):
        remainders.setdefault((r.order_id, r.receipt_id), r)
    rows = []
    for a in advances:
        r = remainders.get((a.order_id, a.receipt_id))
        paid = factoring_due_of(r) if r else None
        interest, days = factoring_interest_amount(a.amount, r.factoring_rate if r else 0, a.payment_date, paid)
        rows.append({
            'date': _as_date(a.payment_date), 'customer': a.order.customer, 'paid_date': paid,
            'ref': _factoring_doc_ref(a), 'full': round_money(a.amount + (r.amount if r else 0)),
            'advance': round_money(a.amount), 'days': days,
            # หักภายหลัง: เอกสารวันเบิกยังไม่หักดอกเบี้ย (ยอดในคอลัมน์ = ประมาณการ)
            'interest': round_money(a.factoring_interest) if a.factoring_interest_upfront else interest,
            'interest_upfront': a.factoring_interest_upfront, 'fee': round_money(a.factoring_fee),
        })
    return rows


def _factoring_doc_totals(day, rows, account):
    # จัดกลุ่มตามลูกหนี้ + วันครบกำหนด (เหมือน Batch ในเอกสารไอร่า)
    groups = {}
    for row in rows:
        key = (row['customer'].pk if row['customer'] else 0, row['paid_date'])
        groups.setdefault(key, {'customer': row['customer'], 'paid_date': row['paid_date'], 'rows': []})
        groups[key]['rows'].append(row)
    batches = sorted(groups.values(), key=lambda g: (g['paid_date'] or day,
                                                    g['customer'].company_name if g['customer'] else ''))
    for g in batches:
        g['rows'].sort(key=lambda r: r['ref'])
        for key in ('full', 'advance', 'interest'):
            g[key] = sum((r[key] for r in g['rows']), Decimal(0))
    advance = sum((r['advance'] for r in rows), Decimal(0))
    interest = sum((r['interest'] for r in rows if r['interest_upfront']), Decimal(0))
    fee = sum((r['fee'] for r in rows), Decimal(0))
    wht = factoring_doc_wht(account, day)
    adj = FactoringDocAdjustment.objects.filter(bank_account=account, doc_date=day).first()
    return {'date': day, 'batches': batches, 'count': len(rows), 'advance': advance,
            'full': sum((r['full'] for r in rows), Decimal(0)), 'interest': interest, 'fee': fee, 'wht': wht,
            'wht_manual': adj is not None and adj.wht_amount is not None,
            'interest_later': any(not r['interest_upfront'] for r in rows),
            'customers': sorted({g['customer'].company_name for g in batches if g['customer']}),
            'net': advance - interest - fee + wht}


FACTORING_DEDUCTION_REF = 'หัก DC/Rebate/ลดหนี้'


def factoring_settlement(account, day):
    """ใบแจ้งรายละเอียดการชำระหนี้: ส่วนที่เหลือ (REMAINDER) ที่แฟคตอริ่งโอนให้เราวันนี้ — แบบเอกสารไอร่า
    (1) ลูกค้าจ่าย (ยอดเต็ม - DC/Rebate/ลดหนี้) (2) ยอดเบิกที่ตัดคืน (3) ค่าโอนสิทธิส่งคืน (4) ค่าโอนสิทธิเก็บเพิ่ม
    (6) เงินของลูกค้าสำหรับ IV ที่ไม่ได้ขาย (7) อื่นๆ -> (8) ยอดที่โอนให้เรา = (1)-(2)+(3)-(4)-(5)+(6)+(7)"""
    remainders = list(SalesPayment.objects.filter(bank_account=account, factoring_role='REMAINDER', payment_date=day)
                      .select_related('order__customer', 'receipt').order_by('id'))
    if not remainders:
        return None
    advances = {}
    for a in SalesPayment.objects.filter(order_id__in={r.order_id for r in remainders}, factoring_role='ADVANCE'):
        advances.setdefault((a.order_id, a.receipt_id), a)
    groups = {}
    for r in remainders:
        a = advances.get((r.order_id, r.receipt_id))
        due, paid = factoring_due_of(r), r.factoring_customer_paid_date
        charge = round_money(r.factoring_interest or 0)
        customer = r.order.customer
        g = groups.setdefault(customer.pk if customer else 0, {'customer': customer, 'rows': [], 'paid_dates': set()})
        g['paid_dates'].add(paid)
        g['rows'].append({
            'ref': _factoring_doc_ref(r), 'full': round_money(r.amount + (a.amount if a else 0)),
            'advance': round_money(a.amount if a else 0), 'paid_date': paid, 'due_date': due,
            'days': (_as_date(paid) - _as_date(due)).days if paid and due else 0,
            'extra': max(charge, Decimal(0)), 'refund': max(-charge, Decimal(0)),
        })
    # หัก DC/Rebate/ลดหนี้ (ก้อนรวม) + รายการ A6 ที่ชำระตามกำหนด (1 บรรทัดต่องวด) — ต่อท้ายกันใน "ลูกค้าหักจากยอดชำระ"
    deductions = (BankTransaction.objects.filter(factoring_payment__in=remainders)
                  .filter(models.Q(reference=FACTORING_DEDUCTION_REF) | models.Q(rebate_installment__isnull=False))
                  .select_related('factoring_payment__order').order_by(models.F('rebate_installment_id').asc(nulls_first=True), 'id'))
    for t in deductions:
        g = groups.get(t.factoring_payment.order.customer_id or 0)
        if g is not None:
            g.setdefault('deductions', []).append({
                'amount': -t.amount, 'description': t.description,
                # ก้อนรวม DC/Rebate: วันที่รายการอยู่ในรอบเดือนที่หัก (วันลูกค้าจ่ายในเดือนนั้น) -> กดดูราย IV ได้
                'customer_id': t.factoring_payment.order.customer_id,
                'month': _as_date(t.txn_date).replace(day=1) if t.reference == FACTORING_DEDUCTION_REF else None})
    batches = []
    for g in sorted(groups.values(), key=lambda g: g['customer'].company_name if g['customer'] else ''):
        g['rows'].sort(key=lambda r: r['ref'])
        for key in ('full', 'advance', 'extra', 'refund'):
            g[key] = sum((r[key] for r in g['rows']), Decimal(0))
        g['deducted'] = sum((d['amount'] for d in g.get('deductions', [])), Decimal(0))
        g['paid'] = g['full'] - g['deducted']
        # เงินที่ลูกค้าโอนเข้าแฟคตอริ่งวันเดียวกันสำหรับใบที่ไม่ได้ขาย (ผ่าน 100%)
        g['other'] = (SalesPayment.objects.filter(
            bank_account=account, factoring_role='', deduction_kind='', amount__gt=0,
            order__customer=g['customer'], payment_date__in=[d for d in g['paid_dates'] if d])
            .aggregate(t=Sum('amount'))['t'] or Decimal(0))
        g['transfer'] = g['paid'] + g['other']
        g['reserve'] = g['paid'] - g['advance'] + g['refund'] - g['extra'] + g['other']
        batches.append(g)
    total = {k: sum((g[k] for g in batches), Decimal(0))
             for k in ('full', 'advance', 'extra', 'refund', 'deducted', 'paid', 'other', 'transfer')}
    total['reserve'] = total['paid'] - total['advance'] + total['refund'] - total['extra'] + total['other']
    return {'date': _as_date(day), 'batches': batches, 'total': total, 'count': len(remainders),
            'customers': [g['customer'].company_name for g in batches if g['customer']]}


def factoring_deduction_kind_totals(customer_id, month):
    """{'DC': ยอดหัก, 'REBATE': ยอดหัก} ของลูกค้าในรอบเดือน (ตัวเลขเดียวกับที่ resync_factoring_month ใส่ในคำอธิบาย)"""
    totals = {k: -(v or 0) for k, v in SalesPayment.objects.filter(
        order__customer_id=customer_id, deduct_month=month).exclude(deduction_kind='')
        .values_list('deduction_kind').order_by().annotate(t=Sum('amount'))}
    return {k: v for k, v in totals.items() if v}


def factoring_deduction_detail(customer_id, month, kind):
    """ที่มาของยอดหัก DC/Rebate ของลูกค้าในรอบเดือน: 1 บรรทัดต่อใบ IV (รวมทุกรายการส่งของในใบ)"""
    payments = list(SalesPayment.objects.filter(order__customer_id=customer_id, deduct_month=month, deduction_kind=kind)
                    .select_related('order', 'deduction_log').order_by('id'))
    logs = [p.deduction_log for p in payments if p.deduction_log_id]
    receipt_of = _delivery_receipts(logs) if logs else {}
    receipts = SalesReceipt.objects.in_bulk({rid for rid in receipt_of.values() if rid})
    rows = {}
    for p in payments:
        receipt = receipts.get(receipt_of.get(p.deduction_log_id)) if p.deduction_log_id else None
        key = ('IV', receipt.pk) if receipt else ('SO', p.order_id)
        row = rows.setdefault(key, {
            'receipt': receipt, 'order': p.order, 'ref': receipt.receipt_number if receipt else p.order.so_number,
            'date': receipt.shipped_date if receipt else (
                _delivery_local_date(p.deduction_log.shipped_date) if p.deduction_log_id else _as_date(p.payment_date)),
            'doc_total': receipt.grand_total if receipt else None, 'base': Decimal(0), 'amount': Decimal(0), 'lines': 0})
        row['amount'] += -p.amount
        row['lines'] += 1
        if p.deduction_log_id:
            row['base'] += p.deduction_log.shipment_value or 0
    rows = sorted(rows.values(), key=lambda r: (r['date'], r['ref']))
    return {'rows': rows, 'total': sum((r['amount'] for r in rows), Decimal(0)),
            'base': sum((r['base'] for r in rows), Decimal(0)),
            'doc_total': sum((r['doc_total'] or 0 for r in rows), Decimal(0))}


def factoring_settlement_days(account):
    return sorted({_as_date(d) for d in SalesPayment.objects.filter(
        bank_account=account, factoring_role='REMAINDER').values_list('payment_date', flat=True)}, reverse=True)


def factoring_documents(account):
    """รายการเอกสารรับซื้อหนี้ของบัญชีแฟคตอริ่ง: 1 ฉบับต่อวันเงินเบิกเข้า เรียงใหม่ -> เก่า"""
    by_day = {}
    for row in factoring_document_rows(account):
        by_day.setdefault(row['date'], []).append(row)
    return [_factoring_doc_totals(day, rows, account) for day, rows in sorted(by_day.items(), reverse=True)]


def factoring_document(account, day):
    rows = factoring_document_rows(account, day)
    return _factoring_doc_totals(day, rows, account) if rows else None


def _is_factoring(account):
    return bool(account and account.account_type == 'FACTORING' and account.linked_account_id)


def factoring_fee_amount(sale_amount, fee_percent):
    """ค่าธรรมเนียมแฟคตอริ่ง = ยอดที่ขาย × % ค่าธรรมเนียม"""
    return round_money((sale_amount or 0) * (fee_percent or 0) / 100)


def _factoring_batch_key(p):
    """ลูกหนี้ 1 รายต่อวันเงินเบิกต่อบัญชี = 1 Batch (ค่าธรรมเนียมขั้นต่ำคิดต่อ Batch)"""
    return (p.bank_account_id, _as_date(p.payment_date), p.order.customer_id)


def factoring_batch_fees(account, day, customer_id):
    """ค่าธรรมเนียมของ Batch {advance_id: ค่าธรรมเนียม} — รวม = ยอดที่ขายทั้ง Batch × % (ไม่ต่ำกว่าขั้นต่ำ)
    แบ่งลงแต่ละใบตาม % ของใบ เศษ/ส่วนที่เติมให้ถึงขั้นต่ำลงใบสุดท้าย"""
    advances = list(SalesPayment.objects.filter(bank_account=account, factoring_role='ADVANCE', payment_date=day,
                                                order__customer_id=customer_id).order_by('id'))
    if not advances:
        return {}
    remainders = {}
    for r in SalesPayment.objects.filter(order_id__in={a.order_id for a in advances}, factoring_role='REMAINDER'):
        remainders[(r.order_id, r.receipt_id)] = remainders.get((r.order_id, r.receipt_id), 0) + r.amount
    raw = {a.pk: (a.amount + remainders.get((a.order_id, a.receipt_id), 0)) * (a.factoring_fee_percent or 0) / 100
           for a in advances}
    fees = {pk: round_money(v) for pk, v in raw.items()}
    total = round_money(sum(raw.values(), Decimal(0)))
    minimum = round_money(account.factoring_fee_minimum or 0)
    if minimum and total < minimum:
        total = minimum
    fees[advances[-1].pk] += total - sum(fees.values(), Decimal(0))
    return fees


def sync_factoring_advance(order_id, extra_batches=()):
    """เงินเบิกล่วงหน้า: แฟคตอริ่ง -(A - ค่าธรรมเนียม - ดอกเบี้ย) / บัญชีที่ผูก +(A - ค่าธรรมเนียม - ดอกเบี้ย)
    ค่าธรรมเนียม = ยอดที่ขาย (เบิก + ส่วนที่เหลือ) × % ที่เก็บไว้ในแถวเบิก คิดรวมต่อ Batch (ลูกหนี้ + วันเงินเบิก)
    ไม่ต่ำกว่าขั้นต่ำของบัญชี -> คำนวณทุกใบใน Batch เดียวกันใหม่ด้วย (รวม Batch เดิมที่แถวถูกลบ/ย้ายวัน: extra_batches)
    ดอกเบี้ย (เฉพาะ "หักทันที") = เบิก × % × วัน(วันเงินเบิกเข้า -> วันครบกำหนดตอนขาย) ÷ 365
    ค่าธรรมเนียม/ดอกเบี้ยลงสมุดเป็นก้อนรวมต่อวัน (rebuild_factoring_charges)"""
    mine = list(SalesPayment.objects.filter(order_id=order_id, factoring_role='ADVANCE')
                .select_related('order'))
    old_batches = {(t.bank_account_id, t.txn_date, t.factoring_payment.order.customer_id)
                   for t in BankTransaction.objects.filter(factoring_payment__in=mine).select_related(
                       'factoring_payment__order')}
    batches = {_factoring_batch_key(p) for p in mine} | old_batches | set(extra_batches)
    rows = {p.pk: p for p in mine}
    for account_id, day, customer_id in batches:
        for p in SalesPayment.objects.filter(bank_account_id=account_id, factoring_role='ADVANCE', payment_date=day,
                                             order__customer_id=customer_id):
            rows[p.pk] = p
    BankTransaction.objects.filter(factoring_payment__in=list(rows)).delete()
    SalesPayment.objects.filter(pk__in=list(rows)).update(factoring_net=0, factoring_fee=0, factoring_interest=0)
    fee_cache = {}
    for p in SalesPayment.objects.filter(pk__in=list(rows)).select_related(
            'bank_account__linked_account', 'order__customer'):
        if not _is_factoring(p.bank_account):
            continue
        # เงินเบิกไม่ใช่เงินที่ลูกค้าจ่ายเข้าบัญชีแฟคตอริ่ง — สมุดแฟคตอริ่งมีแค่โอนออก (ติดลบ) จนลูกค้าจ่าย
        BankTransaction.objects.filter(sales_payment=p).delete()
        remainders = SalesPayment.objects.filter(order_id=p.order_id, factoring_role='REMAINDER',
                                                 receipt_id=p.receipt_id)
        key = _factoring_batch_key(p)
        if key not in fee_cache:
            fee_cache[key] = factoring_batch_fees(p.bank_account, key[1], key[2])
        fee = fee_cache[key].get(p.pk, Decimal(0))
        interest = Decimal(0)
        r = remainders.order_by('id').first()
        if p.factoring_interest_upfront and r is not None:
            interest, _days = factoring_interest_amount(p.amount, r.factoring_rate, p.payment_date,
                                                        factoring_due_of(r))
        SalesPayment.objects.filter(pk=p.pk).update(factoring_fee=fee, factoring_interest=interest)
        net = p.amount - fee - interest
        # ค่าธรรมเนียม+ดอกเบี้ยมากกว่าเงินเบิก -> ส่วนเกินติดลบค้างในบัญชีแฟคตอริ่ง (เหมือนกรณี DC/Rebate)
        if net > 0:
            parts = [f"ค่าธรรมเนียม {fee:,.2f}" if fee else '', f"ดอกเบี้ย {interest:,.2f}" if interest else '']
            parts = [x for x in parts if x]
            _factoring_transfer(p.bank_account, p, net,
                                "เบิกล่วงหน้า" + (f" (หัก{' + '.join(parts)})" if parts else ""))
    rebuild_factoring_transfers()


def sync_factoring_passthrough(payment):
    """รับเงินปกติ (ไม่ได้ขายแฟคตอริ่ง) เข้าบัญชีแฟคตอริ่ง -> โอนต่อเข้าบัญชีที่ผูก 100% วันเดียวกัน (ไม่หัก ไม่มีดอกเบี้ย)"""
    BankTransaction.objects.filter(factoring_payment=payment).delete()
    SalesPayment.objects.filter(pk=payment.pk).update(factoring_net=0)
    account = (BankAccount.objects.select_related('linked_account').filter(pk=payment.bank_account_id).first()
               if payment.bank_account_id else None)
    if (not payment.factoring_role and not payment.deduction_kind and payment.amount > 0
            and _is_factoring(account)):
        _factoring_transfer(account, payment, round_money(payment.amount), "รับเงิน (ไม่ได้ขายแฟคตอริ่ง)")
    rebuild_factoring_transfers()


def resync_factoring_month(customer_id, month):
    """รอบเดือน `month` ของลูกค้า: ส่วนที่เหลือ (REMAINDER) ที่ลูกค้าจ่ายในเดือนนี้ หักดอกเบี้ย
    แล้วหัก DC/Rebate ที่ผู้ใช้เลือก "หักรอบเดือนนี้" (A5) เหลือเท่าไรโอนเข้าบัญชีที่ผูก
    ไม่พอหัก -> ยกยอดไปหักส่วนที่เหลือถัดไปในเดือนเดียวกัน ถ้ายังไม่พอ ติดลบค้างในบัญชีแฟคตอริ่ง (ผู้ใช้โอนชดเชยเอง)"""
    if not customer_id or not month:
        return
    month = month.replace(day=1)
    next_month = add_months(month, 1, 1)
    remainder_qs = SalesPayment.objects.filter(
        order__customer_id=customer_id, factoring_role='REMAINDER',
        factoring_customer_paid_date__gte=month, factoring_customer_paid_date__lt=next_month)
    remainder_qs.update(factoring_net=0, factoring_interest=0)
    remainders = list(remainder_qs.select_related('bank_account__linked_account', 'order__customer')
                      .order_by('factoring_customer_paid_date', 'id'))
    remainders = [r for r in remainders if _is_factoring(r.bank_account)]
    BankTransaction.objects.filter(factoring_payment__in=[r.pk for r in remainders]).delete()

    # ยอดหัก DC/Rebate ของเดือนนี้: ถ้าลูกค้าจ่ายเดือนนี้ผ่านแฟคตอริ่ง -> ลงบัญชีแฟคตอริ่ง, ไม่งั้นกลับบัญชีหลัก
    deductions = SalesPayment.objects.filter(order__customer_id=customer_id, deduct_month=month
                                             ).exclude(deduction_kind='')
    target = remainders[0].bank_account_id if remainders else None
    if target is None:
        in_fx = deductions.filter(bank_account__account_type='FACTORING')
        if in_fx.exists():
            target = default_bank_account_id()
            deductions = in_fx
        else:
            deductions = deductions.none()
    if target is not None and deductions.exists():
        ids = list(deductions.exclude(bank_account_id=target).values_list('pk', flat=True))
        SalesPayment.objects.filter(pk__in=ids).update(bank_account_id=target)
        if remainders:
            # สมุดแฟคตอริ่ง: DC/Rebate ไม่แยกต่อรายการส่งของ -> รวมเป็นรายการเดียว (สร้างด้านล่าง)
            BankTransaction.objects.filter(sales_payment__in=deductions).delete()
        else:
            for d in SalesPayment.objects.filter(pk__in=deductions.values('pk')).select_related('order__customer'):
                sync_sales_payment_ledger(SalesPayment, d)  # กลับบัญชีหลัก -> รายการแยกตามเดิม

    dc_total = -(SalesPayment.objects.filter(order__customer_id=customer_id, deduct_month=month, deduction_kind='DC')
                 .aggregate(t=Sum('amount'))['t'] or 0)
    rebate_total = -(SalesPayment.objects.filter(order__customer_id=customer_id, deduct_month=month,
                                                 deduction_kind='REBATE').aggregate(t=Sum('amount'))['t'] or 0)
    # ปรับยอด (+ หักเพิ่ม / - หักน้อยลง) ให้ตรงกับที่ลูกค้าหักจริง — กรอกตอนยืนยัน DC/Rebate ใน A5
    adjustments = list(DeductionAdjustment.objects.filter(customer_id=customer_id, month=month).exclude(amount=0)
                       .order_by('kind'))
    adj_total = round_money(sum((a.amount for a in adjustments), Decimal(0)))
    carry = round_money(dc_total + rebate_total) + adj_total
    if remainders:  # หักรวมในยอดส่วนที่เหลือ (รายการรวมด้านล่าง) — ไม่มีแถวแยก
        BankTransaction.objects.filter(deduction_adjustment__in=adjustments).delete()
    else:
        for a in adjustments:  # ไม่ได้จ่ายผ่านแฟคตอริ่งเดือนนี้ -> แถวแยกในบัญชีหลัก (วันกำหนดชำระของลูกค้า)
            BankTransaction.objects.update_or_create(deduction_adjustment=a, defaults={
                'bank_account_id': default_bank_account_id(), 'source_type': 'DC_REBATE',
                'txn_date': deduction_date_in_month(a.customer, month), 'amount': -round_money(a.amount),
                'reference': f"ปรับยอด {a.get_kind_display()}", 'party': a.customer.company_name,
                'description': f"ปรับยอดหัก {a.get_kind_display()} {a.amount:+,.2f} (รอบ {month:%m/%Y})"[:255]})

    # ใบลดหนี้ที่ออกหลังขายแฟคตอริ่ง: หักจากส่วนที่เหลือของลูกค้าในเดือนที่เลือกไว้ที่ใบลดหนี้ (deduct_month)
    allocations = factoring_cn_allocations(customer_id)
    cn_rows = [(cn, allocations[cn.pk]) for cn in CreditNote.objects.filter(pk__in=list(allocations),
                                                                          deduct_month=month).order_by('cn_number')]
    cn_total = sum((amount for _cn, amount in cn_rows), Decimal(0))
    cn_docs = [cn.cn_number for cn, _amount in cn_rows]
    carry += cn_total

    # A6 สัญญาขาย งวดที่เลือก "หักจากเงินลูกค้า" เดือนนี้ — แยก 1 รายการต่องวด (Sale Contract) ไม่รวมกับ DC/Rebate
    contract_installments = list(RebatePayoutPayment.objects.filter(
        models.Q(payout__contract__customer_id=customer_id)
        | models.Q(payout__contract__isnull=True, payout__customer_id=customer_id),
        method='DEDUCT', deduct_month=month)
        .select_related('payout__contract__customer', 'payout__customer').order_by('payout__payout_date', 'payout_id', 'id'))
    combined = carry
    for inst in contract_installments:
        payout = inst.payout
        amount = round_money(inst.amount or 0)
        period = payout.period_label
        part = '' if amount >= round_money(payout.rebate_amount or 0) else ' งวด'
        label = "Sale Contract" if payout.contract_id else (payout.category.name if payout.category_id else "สัญญา")
        fields = {
            'amount': -amount, 'source_type': 'REBATE_PAYOUT',
            'reference': (inst.ref or payout.ref_invoice or f"{label} {payout.display_name}")[:100],
            'party': payout.party_name,
            'description': ' '.join(x for x in (f"หัก {label} {payout.display_name}", period) if x)[:200]
                           + f"{part} (รอบ {month:%m/%Y})",
        }
        if remainders:  # หักจากส่วนที่เหลือที่แฟคตอริ่งโอนให้
            pay_day = min(r.factoring_customer_paid_date or _as_date(r.payment_date) for r in remainders)
            fields.update(bank_account=remainders[0].bank_account, txn_date=pay_day,
                          factoring_payment=remainders[0])
            carry += amount
        else:  # ไม่ได้จ่ายผ่านแฟคตอริ่งเดือนนี้ -> ลงบัญชีหลักแยกรายการ (วันกำหนดชำระของลูกค้า)
            fields.update(bank_account_id=default_bank_account_id(),
                          txn_date=deduction_date_in_month(payout.sales_customer, month), factoring_payment=None)
        BankTransaction.objects.update_or_create(rebate_installment=inst, defaults=fields)

    if remainders and (combined > 0):
        fx0, first = remainders[0].bank_account, remainders[0]
        pay_day = min(r.factoring_customer_paid_date or _as_date(r.payment_date) for r in remainders)
        base = {'bank_account': fx0, 'txn_date': pay_day, 'source_type': 'FACTORING', 'factoring_payment': first,
                'party': first.order.customer.company_name if first.order.customer_id else ''}
        # DC/Rebate + ใบลดหนี้ ของรอบเดือนนี้รวมเป็นก้อนเดียว (ไม่รก) — รายละเอียดอยู่ในคำอธิบาย
        parts = [f"DC {dc_total:,.2f}" if dc_total else '', f"Rebate {rebate_total:,.2f}" if rebate_total else '',
                 f"ลดหนี้ {cn_total:,.2f} ({', '.join(cn_docs)})" if cn_total else '']
        parts += [f"ปรับยอด {a.get_kind_display()} {a.amount:+,.2f}" for a in adjustments]
        BankTransaction.objects.create(amount=-(round_money(dc_total + rebate_total + cn_total) + adj_total),
                                       reference='หัก DC/Rebate/ลดหนี้',
                                       description=f"หัก {' + '.join(p for p in parts if p)} "
                                                   f"(รอบ {month:%m/%Y})"[:255], **base)

    for r in remainders:
        fx = r.bank_account
        # เงินเบิกของชุดเดียวกัน (ทั้ง SO หรือใบ IV เดียวกัน)
        advance = SalesPayment.objects.filter(order_id=r.order_id, factoring_role='ADVANCE',
                                              receipt_id=r.receipt_id).first()
        # วันลูกค้าจ่าย: ลูกค้าโอนเต็มยอด (เบิก + ส่วนที่เหลือ) เข้าบัญชีแฟคตอริ่ง -> สมุดแฟคตอริ่งกลับเป็นบวก
        ref = _factoring_ref(r)
        BankTransaction.objects.update_or_create(sales_payment=r, defaults={
            'bank_account_id': fx.pk, 'source_type': 'SALES_PAYMENT', 'reference': ref,
            'txn_date': r.factoring_customer_paid_date or _as_date(r.payment_date),
            'amount': round_money(r.amount + (advance.amount if advance else 0)),
            'party': r.order.customer.company_name if r.order.customer_id else '',
            'description': (f"{ref} ลูกค้าชำระเข้าแฟคตอริ่ง (เบิกแล้ว {(advance.amount if advance else 0):,.2f}"
                            f" + ส่วนที่เหลือ {r.amount:,.2f})")[:255],
        })
        # หักดอกเบี้ยภายหลัง -> หักจากส่วนที่เหลือ / หักทันที (คิดถึงวันครบกำหนดไปแล้ว) -> ลูกค้าจ่ายก่อน
        # แฟคตอริ่งคืนดอกเบี้ยส่วนเกิน (ติดลบ) จ่ายช้าเก็บเพิ่ม — ลงสมุดเป็นก้อนรวมต่อวัน (rebuild_factoring_charges)
        interest = Decimal(0)
        if advance and not advance.factoring_interest_upfront:
            interest, _days = factoring_interest_amount(advance.amount, r.factoring_rate, advance.payment_date,
                                                        r.factoring_customer_paid_date)
        elif advance:
            interest, _days = factoring_interest_adjustment(advance, r)
        if interest:
            SalesPayment.objects.filter(pk=r.pk).update(factoring_interest=interest)
        available = r.amount - interest
        used = min(carry, max(available, 0)) if carry > 0 else Decimal(0)
        carry -= used
        net = available - used
        # carry ที่เหลือหลังแถวสุดท้าย = ยอดติดลบค้างในบัญชีแฟคตอริ่งเอง (ไม่มีรายการโอน)
        if net > 0:
            label = "ส่วนที่เหลือ" + (f" (หัก DC/Rebate/ลดหนี้ {used:,.2f})" if used else "")
            _factoring_transfer(fx, r, net, label)
    rebuild_factoring_transfers()


def factoring_cn_allocations(customer_id):
    """ใบลดหนี้ของลูกค้าที่แฟคตอริ่งต้องหักคืน {cn_id: ยอด}
    แฟคตอริ่งรับซื้อยอดเต็มของใบเสมอ -> ใบลดหนี้ทุกใบของใบ IV (หรือ SO) ที่ขายแล้ว ไม่ว่าออกก่อนหรือหลังขาย
    ลูกค้าหักเองตอนโอน แฟคตอริ่งจึงหักเต็มจำนวนจากส่วนที่เหลือ (ไม่เกินยอดที่ขายของชุดนั้น)"""
    result = {}
    sets = (SalesPayment.objects.filter(order__customer_id=customer_id).exclude(factoring_role='')
            .values('order_id', 'receipt_id').order_by().annotate(sold=Sum('amount')))
    for g in sets:
        cns = (CreditNote.objects.filter(receipt_id=g['receipt_id']) if g['receipt_id']
               else CreditNote.objects.filter(sales_order_id=g['order_id']))
        left = round_money(g['sold'] or 0)
        for cn in cns.order_by('doc_date', 'id'):
            used = min(left, round_money(cn.grand_total))
            if used > 0:
                result[cn.pk] = result.get(cn.pk, Decimal(0)) + used
                left -= used
    return result


def factoring_cn_entries(account):
    """ใบลดหนี้ที่แฟคตอริ่งหักคืน (แสดงในรายการเอกสารของบัญชีแฟคตอริ่ง) — วันที่ = วันลูกค้าจ่ายแรกในเดือนที่เลือก
    ถ้าเดือนนั้นลูกค้าไม่มีส่วนที่เหลือให้หัก ใช้ "วันกำหนดชำระเงิน" ของลูกค้า และแจ้งว่ายังไม่ได้หัก"""
    entries = []
    customers = (SalesPayment.objects.filter(bank_account=account).exclude(factoring_role='')
                 .values_list('order__customer_id', flat=True).distinct())
    for customer in Customer.objects.filter(pk__in=set(customers)):
        allocations = factoring_cn_allocations(customer.pk)
        for cn in CreditNote.objects.filter(pk__in=list(allocations)).select_related('receipt', 'sales_order'):
            month = cn.deduct_month or _as_date(cn.doc_date).replace(day=1)
            paid = (SalesPayment.objects.filter(
                bank_account=account, order__customer=customer, factoring_role='REMAINDER',
                factoring_customer_paid_date__gte=month, factoring_customer_paid_date__lt=add_months(month, 1, 1))
                .order_by('factoring_customer_paid_date').values_list('factoring_customer_paid_date', flat=True).first())
            entries.append({'cn': cn, 'customer': customer, 'amount': allocations[cn.pk], 'month': month,
                            'date': paid or deduction_date_in_month(customer, month), 'deducted': paid is not None})
    return entries


def factoring_receivable_summary(account, today=None):
    """แถบสรุปค้างรับของบัญชีแฟคตอริ่ง (หน้า M2) — ยอดเต็มยังไม่หัก DC/Rebate
    months: [(เดือน, ส่วนที่เหลือที่ยังไม่ถึงวันรับ, ยอด IV ที่ยังไม่ขายแฟคตอริ่ง, รวม)] แยกตามเดือนที่เงินเข้า
      - ส่วนที่เหลือ (REMAINDER) ในบัญชีนี้ที่วันที่รับเงินยังไม่ถึง
      - IV ค้างรับของลูกค้าที่บัญชีรับโอนคือบัญชีนี้ ที่ยังไม่ขายแฟคตอริ่ง (ตามวันครบกำหนดของใบ)
    dc / rebate: ยอด DC/Rebate ของลูกค้ากลุ่มเดียวกันที่ยังไม่กดยืนยันใน A5"""
    today = today or timezone.localdate()
    months = {}

    def add(day, idx, amount):
        key = (day or today).replace(day=1)
        row = months.setdefault(key, [Decimal(0), Decimal(0)])
        row[idx] += amount or 0

    for day, amount in SalesPayment.objects.filter(bank_account=account, factoring_role='REMAINDER',
                                                   payment_date__gt=today).values_list('payment_date', 'amount'):
        add(_as_date(day), 0, amount)
    so_ids = list(SalesOrder.objects.filter(customer__receiving_account=account,
                                            payment_status__in=('Unpaid', 'Partial')).values_list('id', flat=True))
    for state, left, owed, due in receipt_payment_states(so_ids, today).values():
        if state not in ('PAID', 'SETTLED') and left > 0:
            add(due, 1, left)
    logs = SalesDeliveryLog.objects.filter(sales_order__customer__receiving_account=account,
                                           credit_note_item__isnull=True)
    dc = logs.filter(is_dc_confirmed=False, dc_amount__gt=0).aggregate(t=Sum('dc_amount'))['t'] or Decimal(0)
    rebate = (logs.filter(is_rebate_confirmed=False, rebate_amount__gt=0)
              .aggregate(t=Sum('rebate_amount'))['t'] or Decimal(0))
    return {
        'months': [(m, round_money(r), round_money(u), round_money(r + u)) for m, (r, u) in sorted(months.items())],
        'total': round_money(sum((r + u for r, u in months.values()), Decimal(0))),
        'dc': round_money(dc), 'rebate': round_money(rebate),
    }


_factored_refreshed_on = None


_drafts_confirmed_on = None


def confirm_draft_sales_orders(today=None):
    """SO สถานะ "ร่าง" ที่เลยวันเปิดใบมาแล้ว (ตั้งแต่วันรุ่งขึ้นของวันที่ใบ) -> "ยืนยัน" อัตโนมัติ
    เรียกจาก middleware (ไม่มี cron) — วันละครั้งต่อ process / ใช้ update() ตรงๆ เปลี่ยนแค่สถานะ
    (ไม่ผ่าน save() ที่ออกเลขที่ใบ/คำนวณอื่น)"""
    global _drafts_confirmed_on
    today = today or timezone.localdate()
    if _drafts_confirmed_on == today:
        return 0
    changed = SalesOrder.objects.filter(status='Draft', order_date__lt=today).update(status='Confirmed')
    _drafts_confirmed_on = today
    return changed


def refresh_factored_payment_status(today=None):
    """SO สถานะ "ขายแฟคตอริ่งแล้ว" ที่ส่วนที่เหลือถึงวันรับเงินแล้ว -> คำนวณใหม่ (= รับเงินครบแล้ว)
    เรียกจาก middleware (ไม่มี cron) — วันละครั้งต่อ process"""
    global _factored_refreshed_on
    today = today or timezone.localdate()
    if _factored_refreshed_on == today:
        return
    pending = SalesPayment.objects.filter(factoring_role='REMAINDER', payment_date__gt=today).values('order_id')
    for so in SalesOrder.objects.filter(payment_status='FACTORED').exclude(pk__in=pending):
        so.update_payment_status(today)
    _factored_refreshed_on = today


def _month_of(value):
    return _as_date(value).replace(day=1) if value else None


def sync_factoring_settlement(order_id, extra_batches=()):
    """คำนวณแถวแฟคตอริ่งของ SO ใหม่ทั้งหมด (เงินเบิก + ทุกเดือนที่มีส่วนที่เหลือ)"""
    sync_factoring_advance(order_id, extra_batches)
    customer_id = SalesOrder.objects.filter(pk=order_id).values_list('customer_id', flat=True).first()
    for paid in SalesPayment.objects.filter(order_id=order_id, factoring_role='REMAINDER').values_list(
            'factoring_customer_paid_date', flat=True):
        resync_factoring_month(customer_id, _month_of(paid))


@receiver(models.signals.pre_save, sender=SalesPayment)
def _deduction_month_from_date(sender, instance, **kwargs):
    # รายการหัก DC/Rebate: เดือนที่หัก = เดือนของวันที่รายการ (แก้วันที่ใน A4 -> ย้ายเดือนตาม) จำเดือนเดิมไว้ resync
    instance._old_deduct_month = None
    if instance.pk:
        instance._old_deduct_month = (SalesPayment.objects.filter(pk=instance.pk)
                                      .values_list('deduct_month', flat=True).first())
    if instance.deduction_kind and instance.payment_date:
        instance.deduct_month = _month_of(instance.payment_date)


_PAID_NOTE_RE = re.compile(r'\(ลูกค้าจ่าย \d{2}/\d{2}/\d{4}\)')


@receiver(models.signals.pre_save, sender=SalesPayment)
def _remainder_paid_date_from_payment_date(sender, instance, **kwargs):
    # แถวส่วนที่เหลือ: แก้ "วันรับเงิน" (เช่น ลูกค้าจ่ายช้า เลื่อนไปเดือนถัดไป) -> วันลูกค้าจ่าย = ถอยหลังตามวันทำการ
    # ของบัญชีแฟคตอริ่ง ดอกเบี้ย/รอบหัก DC-Rebate/ยอดโอน คำนวณใหม่ทั้งเดือนเก่าและใหม่ (_factoring_resync)
    instance._old_paid_date = None
    if instance.factoring_role != 'REMAINDER' or not instance.pk or not instance.payment_date:
        return
    old = SalesPayment.objects.filter(pk=instance.pk).values('payment_date', 'factoring_customer_paid_date').first()
    if not old or _as_date(old['payment_date']) == _as_date(instance.payment_date):
        return
    instance._old_paid_date = old['factoring_customer_paid_date']
    settle = (BankAccount.objects.filter(pk=instance.bank_account_id).values_list('settle_business_days', flat=True)
              .first() if instance.bank_account_id else 0) or 0
    paid = subtract_business_days(_as_date(instance.payment_date), settle)
    instance.factoring_customer_paid_date = paid
    note = f"(ลูกค้าจ่าย {paid:%d/%m/%Y})"
    remark = instance.remark or ''
    instance.remark = (_PAID_NOTE_RE.sub(note, remark) if _PAID_NOTE_RE.search(remark)
                       else f"{remark} {note}".strip())[:255]


@receiver(post_save, sender=SalesPayment)
@receiver(post_delete, sender=SalesPayment)
def _factoring_resync(sender, instance, **kwargs):
    if _in_factoring_bulk():
        return
    try:
        customer_id = instance.order.customer_id
    except SalesOrder.DoesNotExist:
        rebuild_factoring_transfers()  # ลบทั้ง SO — แถวแฟคตอริ่ง CASCADE ไปแล้ว เหลือยอดโอนรวมรายวัน
        return
    if instance.factoring_role == 'ADVANCE':
        # ลบแถวเบิก -> ใบอื่นใน Batch เดิมคิดค่าธรรมเนียม (ขั้นต่ำ) ใหม่
        extra = ({(instance.bank_account_id, _as_date(instance.payment_date), customer_id)}
                 if kwargs.get('signal') is post_delete and instance.bank_account_id else set())
        sync_factoring_settlement(instance.order_id, extra)
    elif instance.factoring_role == 'REMAINDER':
        sync_factoring_advance(instance.order_id)  # ค่าธรรมเนียมคิดจากเบิก + ส่วนที่เหลือ
        months = {_month_of(instance.factoring_customer_paid_date),
                  _month_of(getattr(instance, '_old_paid_date', None))} - {None}
        for month in sorted(months):
            resync_factoring_month(customer_id, month)
    elif instance.deduction_kind:
        for month in {instance.deduct_month, getattr(instance, '_old_deduct_month', None)} - {None}:
            resync_factoring_month(customer_id, month)
    elif kwargs.get('signal') is post_save:
        sync_factoring_passthrough(instance)
    else:
        rebuild_factoring_transfers()  # ลบแถวรับเงินปกติที่เคยโอนต่อจากบัญชีแฟคตอริ่ง


@receiver(models.signals.pre_save, sender=BankAccount)
def _factoring_settings_before(sender, instance, **kwargs):
    instance._fx_old = (BankAccount.objects.filter(pk=instance.pk)
                        .values('factoring_fee_minimum').first() if instance.pk else None)


@receiver(post_save, sender=BankAccount)
def _factoring_settings_after(sender, instance, created, **kwargs):
    # แก้ค่าธรรมเนียมขั้นต่ำ -> คิดค่าธรรมเนียมทุก Batch ของบัญชีนี้ใหม่
    old = getattr(instance, '_fx_old', None)
    if created or not old or instance.account_type != 'FACTORING':
        return
    if old['factoring_fee_minimum'] != instance.factoring_fee_minimum:
        for order_id in set(SalesPayment.objects.filter(bank_account=instance, factoring_role='ADVANCE')
                            .values_list('order_id', flat=True)):
            sync_factoring_advance(order_id)


def deduction_date_in_month(customer, month):
    """วันที่ลงรายการหัก DC/Rebate ในรอบเดือนที่เลือก = "วันกำหนดชำระเงิน" ของลูกค้าในเดือนนั้น"""
    day = customer.payment_day if customer and customer.payment_day else 1
    return add_months(month.replace(day=1), 0, max(1, min(day, 31)))


def apply_dc_rebate_deduction(log, kind, month):
    """ยืนยัน DC/Rebate ของรายการส่งของ -> รายการหัก (SalesPayment ติดลบ) 1 แถวต่อ log+ประเภท
    เลือกเดือนใหม่ = ย้ายแถวเดิม (ไม่สร้างซ้ำ) แล้วแฟคตอริ่งคำนวณใหม่ทั้งเดือนเก่า/ใหม่ผ่าน signal"""
    amount = log.dc_amount if kind == 'DC' else log.rebate_amount
    if not amount or amount <= 0:
        return None
    customer = log.sales_order.customer
    label = 'DC' if kind == 'DC' else 'Rebate'
    payment = (SalesPayment.objects.filter(deduction_log=log, deduction_kind=kind).order_by('id').first()
               or SalesPayment(deduction_log=log, deduction_kind=kind))
    payment.order = log.sales_order
    payment.amount = -round_money(amount)
    payment.payment_date = deduction_date_in_month(customer, month)
    payment.remark = f"หักค่า {label} สินค้า {log.product.name} [REF-ID:{log.id}] รอบ {month:%m/%Y}"[:200]
    payment.save()
    return payment


class DeductionAdjustment(models.Model):
    """ปรับยอดหัก DC/Rebate ของรอบเดือน ให้ตรงกับที่ลูกค้าหักจริง (กรอกตอนยืนยันใน A5)
    + = หักเพิ่ม / - = หักน้อยลง — 1 ยอดต่อ (ลูกค้า, เดือน, ประเภท), รวมในรายการ "หัก DC/Rebate/ลดหนี้" ของเดือนนั้น"""
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='deduction_adjustments',
                                 verbose_name="ลูกค้า")
    month = models.DateField(verbose_name="หักรอบเดือน")
    kind = models.CharField(max_length=10, choices=SalesPayment.DEDUCTION_KINDS, verbose_name="ประเภท")
    amount = models.DecimalField(max_digits=18, decimal_places=4, verbose_name="ปรับยอด (+ หักเพิ่ม / - หักน้อยลง)")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('customer', 'month', 'kind')
        verbose_name = "ปรับยอดหัก DC/Rebate"
        verbose_name_plural = "ปรับยอดหัก DC/Rebate"

    def __str__(self):
        return f"{self.customer} {self.get_kind_display()} {self.month:%m/%Y} {self.amount:+,.2f}"


@receiver(post_save, sender=DeductionAdjustment)
@receiver(post_delete, sender=DeductionAdjustment)
def _deduction_adjustment_resync(sender, instance, **kwargs):
    if not _in_factoring_bulk():
        resync_factoring_month(instance.customer_id, instance.month)


def set_deduction_adjustment(customer_id, month, kind, amount):
    """ตั้งยอดปรับของ (ลูกค้า, เดือน, ประเภท): 0 = ลบยอดปรับ"""
    month = month.replace(day=1)
    if not amount:
        DeductionAdjustment.objects.filter(customer_id=customer_id, month=month, kind=kind).delete()
        return None
    adj, _ = DeductionAdjustment.objects.update_or_create(customer_id=customer_id, month=month, kind=kind,
                                                          defaults={'amount': amount})
    return adj


def apply_dc_rebate_deductions_bulk(logs, kinds, month):
    """ยืนยัน DC/Rebate หลายรายการพร้อมกัน (action A5): ทีละแถวผ่าน signal = คำนวณแฟคตอริ่งทั้งเดือนใหม่ทุกแถว
    (หลายร้อยแถว -> timeout) — ปิดการคำนวณรายแถว แล้วคำนวณครั้งเดียวต่อ (ลูกค้า, เดือน) ทั้งเดือนเดิมและเดือนใหม่
    ติ๊กสถานะด้วย update (ไม่ save() แถวส่งของ = ไม่คำนวณสต็อก/IV ใหม่) — คืนจำนวนรายการ"""
    from django.db import transaction
    flags = {'DC': 'is_dc_confirmed', 'REBATE': 'is_rebate_confirmed'}
    logs = list(logs)
    month = month.replace(day=1)
    with transaction.atomic():
        months = set()
        existing = {}
        for p in SalesPayment.objects.filter(deduction_log__in=logs, deduction_kind__in=kinds).order_by('-id'):
            existing[(p.deduction_log_id, p.deduction_kind)] = p  # แถวแรก (id น้อยสุด) ชนะ เหมือนทีละแถว
        _factoring_bulk.active, _factoring_bulk.rebuild = True, False
        try:
            # ทีละแถวผ่าน save() = ~15 query ต่อแถว (สถานะ SO + สมุดบัญชี) — 1,400 แถวเกิน timeout 60 วิ
            # -> สร้าง/แก้แถวหักเป็นชุด, สมุดบัญชีเป็นชุด, สถานะ SO ครั้งเดียวต่อใบ
            default_bank = default_bank_account_id()
            to_create, to_update, touched_orders = [], [], set()
            for log in logs:
                customer = log.sales_order.customer
                for kind in kinds:
                    old = existing.get((log.pk, kind))
                    if old is not None and old.deduct_month:
                        months.add((customer.pk if customer else None, old.deduct_month))
                    amount = log.dc_amount if kind == 'DC' else log.rebate_amount
                    if not amount or amount <= 0:
                        continue
                    label = 'DC' if kind == 'DC' else 'Rebate'
                    payment = old or SalesPayment(deduction_log=log, deduction_kind=kind, bank_account_id=default_bank)
                    payment.order_id = log.sales_order_id
                    payment.amount = -round_money(amount)
                    payment.payment_date = deduction_date_in_month(customer, month)
                    payment.deduct_month = month
                    payment.remark = f"หักค่า {label} สินค้า {log.product.name} [REF-ID:{log.id}] รอบ {month:%m/%Y}"[:200]
                    (to_update if old is not None else to_create).append(payment)
                    touched_orders.add(log.sales_order_id)
                    months.add((customer.pk if customer else None, month))
            SalesPayment.objects.bulk_update(to_update, ['order', 'amount', 'payment_date', 'deduct_month', 'remark'],
                                             batch_size=500)
            created = SalesPayment.objects.bulk_create(to_create, batch_size=500)
            payments = to_update + list(created)
            if any(p.pk is None for p in payments):  # ฐานข้อมูลที่ไม่คืน id -> อ่านกลับ
                payments = list(SalesPayment.objects.filter(deduction_log__in=logs, deduction_kind__in=kinds))
            # สมุดบัญชี: แถวละรายการเหมือน sync_sales_payment_ledger (เดือนที่จ่ายผ่านแฟคตอริ่ง resync จะรวม/ลบให้)
            BankTransaction.objects.filter(sales_payment__in=[p.pk for p in payments]).delete()
            orders = {o.pk: o for o in SalesOrder.objects.filter(pk__in=touched_orders).select_related('customer')}
            BankTransaction.objects.bulk_create([BankTransaction(
                sales_payment_id=p.pk, bank_account_id=p.bank_account_id, txn_date=_as_date(p.payment_date),
                amount=round_money(p.amount), source_type='DC_REBATE',
                reference=orders[p.order_id].so_number or '',
                party=orders[p.order_id].customer.company_name if orders[p.order_id].customer_id else '',
                description=(p.remark or '')[:255]) for p in payments], batch_size=500)
            for order in orders.values():
                order.update_payment_status()
            SalesDeliveryLog.objects.filter(pk__in=[log.pk for log in logs]).update(**{flags[k]: True for k in kinds})
            for customer_id, m in sorted(months - {(None, None)}, key=lambda x: (x[0] or 0, x[1] or datetime.date.min)):
                resync_factoring_month(customer_id, m)
        finally:
            _factoring_bulk.active = False
        if _factoring_bulk.rebuild:
            _rebuild_factoring_transfers()
    return len(logs)


# ==========================================
# O3. แผนกผลิต / O4. เครื่องจักร (กำลังการผลิตของเครื่องต่อสินค้า)
# ==========================================
class ProductionDepartment(models.Model):
    name = models.CharField(max_length=150, unique=True, verbose_name="ชื่อแผนก",
                            error_messages={'unique': "มีแผนกชื่อนี้อยู่แล้ว กรุณาใช้ชื่ออื่น"})
    labor_cost_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, default=0, validators=[MinValueValidator(0)],
        verbose_name="ค่าแรงต่อชั่วโมง (บาท)")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")

    class Meta:
        ordering = ['name']
        verbose_name = "แผนกผลิต"
        verbose_name_plural = "O3. แผนกผลิต"

    def __str__(self):
        return self.name


class Machine(models.Model):
    name = models.CharField(max_length=150, unique=True, verbose_name="ชื่อเครื่องจักร",
                            error_messages={'unique': "มีเครื่องจักรชื่อนี้อยู่แล้ว กรุณาใช้ชื่ออื่น (ถ้าเป็นเครื่องเหมือนกัน ใช้ action คัดลอกเครื่องจักร)"})
    machine_type = models.CharField(max_length=150, blank=True, verbose_name="ประเภทเครื่องจักร")
    department = models.ForeignKey(
        ProductionDepartment, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='machines', verbose_name="แผนกผลิต")
    daily_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(0), MaxValueValidator(24)],
                                      verbose_name="เวลาผลิตต่อวัน (ชม.)",
                                      help_text="ว่าง = 24 ชม. — เป็นค่าเริ่มต้นของเวลาเต็มใน O5 แผนงานผลิต (แก้รายวันใน O5 ได้)")
    notes = models.TextField(blank=True, verbose_name="หมายเหตุ")

    @property
    def default_day_hours(self):
        return self.daily_hours if self.daily_hours is not None else PLAN_DEFAULT_HOURS

    class Meta:
        ordering = ['name']
        verbose_name = "เครื่องจักร"
        verbose_name_plural = "O4. เครื่องจักร"

    def __str__(self):
        return self.name


class MachineProductCapacity(models.Model):
    """การผลิตสินค้า 1 รายการบนเครื่องนี้: ได้ผลผลิต output_qty ใช้เวลา hours ชม.
    สั่งผลิตขั้นต่ำ min_lot, ในแต่ละ min_lot มีของเสีย scrap_per_lot, ใช้คน workers คน"""
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE, related_name='capacities',
                                verbose_name="เครื่องจักร")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='machine_capacities',
                                limit_choices_to={'has_bom': True}, verbose_name="สินค้า (มี BOM)")
    # ว่าง = ใช้กับทุกบาร์โค้ดของสินค้า (ที่ไม่มีแถวระบุบาร์ของตัวเอง) — ดู machine_capacities_for
    barcode_obj = models.ForeignKey('ProductBarcode', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='machine_capacities', verbose_name="บาร์โค้ด")
    output_qty = models.DecimalField(max_digits=18, decimal_places=4,
                                     validators=[MinValueValidator(Decimal('0.0001'))],
                                     verbose_name="ผลผลิต")
    hours = models.DecimalField(max_digits=18, decimal_places=4,
                                validators=[MinValueValidator(Decimal('0.0001'))],
                                verbose_name="เวลาที่ใช้ (ชม.)")
    min_lot = models.DecimalField(max_digits=18, decimal_places=4, default=0,
                                  validators=[MinValueValidator(0)],
                                  verbose_name="หน่วยผลิต (ขั้นต่ำ)")
    scrap_per_lot = models.DecimalField(max_digits=18, decimal_places=4, default=0,
                                        validators=[MinValueValidator(0)],
                                        verbose_name="ของเสียต่อหน่วยผลิต")
    workers = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)],
                                          verbose_name="จำนวนคน")

    class Meta:
        verbose_name = "สินค้าที่ผลิตได้"
        verbose_name_plural = "สินค้าที่ผลิตได้"
        constraints = [
            models.UniqueConstraint(fields=['machine', 'barcode_obj'], condition=models.Q(barcode_obj__isnull=False),
                                    name='uniq_machine_barcode_capacity'),
            models.UniqueConstraint(fields=['machine', 'product'], condition=models.Q(barcode_obj__isnull=True),
                                    name='uniq_machine_product_nobarcode_capacity'),
        ]

    def __str__(self):
        return f"{self.machine} - {self.product}"

    def clean(self):
        if self.barcode_obj_id and self.product_id and self.barcode_obj.product_id != self.product_id:
            raise ValidationError({'barcode_obj': f"บาร์โค้ด '{self.barcode_obj}' ไม่ใช่ของสินค้า '{self.product}'"})
        if (self.min_lot is not None and self.scrap_per_lot is not None
                and self.min_lot > 0 and self.scrap_per_lot > self.min_lot):
            raise ValidationError({'scrap_per_lot': "ของเสียต้องไม่มากกว่าหน่วยผลิต (ขั้นต่ำ)"})


def machine_capacities_for(product_id, barcode=None):
    """แถวกำลังการผลิต (O4) ที่ใช้กับสินค้า/บาร์โค้ดนี้: แถวที่ระบุบาร์นี้ก่อน ไม่มีก็ใช้แถวที่ไม่ระบุบาร์ของสินค้า"""
    if not product_id:
        return []
    rows = list(MachineProductCapacity.objects.filter(product_id=product_id)
                .select_related('machine').order_by('machine__name', 'id'))
    if barcode is not None:
        exact = [c for c in rows if c.barcode_obj_id == barcode.pk]
        if exact:
            return exact
    return [c for c in rows if c.barcode_obj_id is None]


def _fmt_qty(value):
    text = f"{value:,.4f}"
    return text.rstrip('0').rstrip('.') if '.' in text else text


def machine_capacity_summary(capacities):
    """(ประเภทเครื่องจักร, ผลผลิต/เวลา) สำหรับแสดงผลใน O1/O2 — เครื่องที่คัดลอกมา (#1 #2) ค่าเหมือนกันแสดงครั้งเดียว
    ไม่มีข้อมูล = ('-', '-')"""
    if not capacities:
        return '-', '-'
    types, rates = [], []
    for c in capacities:
        label = c.machine.machine_type or c.machine.name
        if label not in types:
            types.append(label)
        rate = (label, _fmt_qty(c.output_qty), _fmt_qty(c.hours))
        if rate not in rates:
            rates.append(rate)
    multi = len(types) > 1
    rate_text = ", ".join(f"{t}: {o} / {h} ชม." if multi else f"{o} / {h} ชม." for t, o, h in rates)
    return ", ".join(types), rate_text


def bom_barcode(bom):
    """บาร์โค้ดของสูตร (ชื่อสูตร == รหัสบาร์โค้ดของสินค้า) ไม่ตรงบาร์ไหน = None (สูตรรวม)"""
    if not bom or not bom.product_id:
        return None
    return ProductBarcode.objects.filter(product_id=bom.product_id, code=bom.name).first()


PLAN_ACTIVE_STATUSES = ('Draft', 'Started', 'Finished')  # ใบที่ยังต้องผลิต (ไม่รวมปิดงาน/ยกเลิก)
PLAN_DEFAULT_HOURS = Decimal('24')                       # เวลาเต็มของเครื่องต่อวัน (แก้รายวันได้ที่ MachineDayCapacity)


class ProductionPlanSlot(models.Model):
    """O5 แผนงานผลิต: ใบสั่งผลิตลงเครื่องจักร วันไหน จำนวนเท่าไร (ใบเดียวแบ่งลงหลายวัน/หลายเครื่องได้)
    ยอดที่ยังต้องวางแผน = จำนวนวางแผนของใบ - รวม quantity ทุกวัน (วันในอดีตถือว่าผลิตตามนี้)"""
    order = models.ForeignKey(ProductionOrder, on_delete=models.CASCADE, related_name='plan_slots', verbose_name="ใบสั่งผลิต")
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE, related_name='plan_slots', verbose_name="เครื่องจักร")
    plan_date = models.DateField(db_index=True, verbose_name="วันที่")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)], verbose_name="จำนวน")
    sequence = models.PositiveIntegerField(default=0, verbose_name="ลำดับในเครื่อง")
    # ติ๊กแล้ว = ใบสั่งผลิตไม่ใช่ร่าง + กรอก "ผลิตได้" ได้ (ยอดอยู่ที่ ProductionLog.plan_slot) ; เอาติ๊กออก = ลบแถวรับนั้น
    started = models.BooleanField(default=False, verbose_name="เริ่มผลิต")

    class Meta:
        ordering = ['plan_date', 'sequence', 'id']
        verbose_name = "แผนงานผลิต"
        verbose_name_plural = "แผนงานผลิต"
        constraints = [
            models.UniqueConstraint(fields=['order', 'machine', 'plan_date'], name='uniq_plan_slot_order_machine_date'),
        ]

    def __str__(self):
        return f"{self.plan_date} {self.machine} {self.order.pd_number} x{self.quantity}"


class MachineDayCapacity(models.Model):
    """เวลาเต็มของเครื่องในวันนั้น (ไม่มีแถว = PLAN_DEFAULT_HOURS)"""
    machine = models.ForeignKey(Machine, on_delete=models.CASCADE, related_name='day_capacities', verbose_name="เครื่องจักร")
    plan_date = models.DateField(verbose_name="วันที่")
    hours = models.DecimalField(max_digits=6, decimal_places=2,
                                validators=[MinValueValidator(0), MaxValueValidator(24)], verbose_name="เวลาเต็ม (ชม.)")

    class Meta:
        verbose_name = "เวลาเต็มเครื่องจักรรายวัน"
        verbose_name_plural = "เวลาเต็มเครื่องจักรรายวัน"
        constraints = [
            models.UniqueConstraint(fields=['machine', 'plan_date'], name='uniq_machine_day_capacity'),
        ]


def plan_unit_hours(order, machine_id):
    """ชั่วโมงต่อ 1 หน่วยของใบนี้บนเครื่องนี้ (เวลา / ผลผลิต จาก O4) — None = เครื่องนี้ยังไม่ได้ตั้งผลผลิตของสินค้านี้"""
    rows = [c for c in machine_capacities_for(order.product_id, order.barcode_obj) if c.machine_id == machine_id]
    cap = rows[0] if rows else MachineProductCapacity.objects.filter(
        machine_id=machine_id, product_id=order.product_id, barcode_obj__isnull=True).first()
    return (cap.hours / cap.output_qty) if cap else None
