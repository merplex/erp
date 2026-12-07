import datetime

from django.test import TestCase, override_settings

from .models import Customer, SalesOrder, SalesReceipt, generate_number


class DocumentNumberByDateTests(TestCase):
    """เดือนในเลขที่เอกสาร (SO/IV) ต้องตามวันที่ของเอกสาร ไม่ใช่วันที่กดบันทึก"""

    def setUp(self):
        self.customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0')

    def make_so(self, order_date):
        return SalesOrder.objects.create(customer=self.customer, order_date=order_date)

    def test_generate_number_uses_ref_date(self):
        self.assertEqual(generate_number('SO', SalesOrder, 'so_number', datetime.date(2026, 9, 21)),
                         'SO-202609-0001')

    def test_new_so_uses_order_date_month_and_continues_sequence(self):
        self.assertEqual(self.make_so(datetime.date(2026, 9, 1)).so_number, 'SO-202609-0001')
        self.assertEqual(self.make_so(datetime.date(2026, 10, 1)).so_number, 'SO-202610-0001')
        self.assertEqual(self.make_so(datetime.date(2026, 9, 30)).so_number, 'SO-202609-0002')

    def test_edit_order_date_to_other_month_renumbers_at_end(self):
        for _ in range(3):
            self.make_so(datetime.date(2026, 9, 5))
        so = self.make_so(datetime.date(2026, 10, 5))
        self.assertEqual(so.so_number, 'SO-202610-0001')
        so.order_date = datetime.date(2026, 9, 28)
        so.save()
        so.refresh_from_db()
        self.assertEqual(so.so_number, 'SO-202609-0004')

    def test_edit_within_same_month_keeps_number(self):
        so = self.make_so(datetime.date(2026, 9, 5))
        so.order_date = datetime.date(2026, 9, 20)
        so.save()
        self.assertEqual(so.so_number, 'SO-202609-0001')

    def test_legacy_mismatched_number_not_renumbered_on_plain_save(self):
        so = self.make_so(datetime.date(2026, 10, 5))
        SalesOrder.objects.filter(pk=so.pk).update(order_date=datetime.date(2026, 9, 5))
        so.refresh_from_db()
        so.save()
        self.assertEqual(so.so_number, 'SO-202610-0001')

    def test_receipt_uses_shipped_date_month(self):
        so = self.make_so(datetime.date(2026, 9, 1))
        r = SalesReceipt.objects.create(sales_order=so, shipped_date=datetime.date(2026, 9, 21))
        self.assertEqual(r.receipt_number, 'IV-202609-0001')


class BOMSelfReferenceCostTests(TestCase):
    """สูตร BOM ที่มีตัวสินค้าเอง (ตรงๆ หรือผ่านสูตรวัตถุดิบ) เป็นวัตถุดิบ ห้ามทำให้ต้นทุนวนคูณเพิ่มทุกครั้งที่คำนวณใหม่"""

    def setUp(self):
        from decimal import Decimal
        from .models import BOM, BOMIngredient, Product, ProductSupplier, Supplier
        self.Decimal, self.BOM, self.BOMIngredient = Decimal, BOM, BOMIngredient
        supplier = Supplier.objects.create(company_name='S', contact_person='P', address='A', phone='0')
        self.product = Product.objects.create(name='X', has_bom=True, sale_price=0)
        ProductSupplier.objects.create(product=self.product, supplier=supplier, latest_buy_price=Decimal('10'))
        self.product.refresh_from_db()

    def recalc_times(self, n):
        for _ in range(n):
            self.product.refresh_from_db()
            self.product.recalc_cost_and_price()
        self.product.refresh_from_db()

    def test_pack_bom_of_itself_does_not_inflate_cost(self):
        bom = self.BOM.objects.create(product=self.product, name='PACK12')
        self.BOMIngredient.objects.create(bom=bom, material=self.product, quantity=12)
        self.recalc_times(5)
        self.assertEqual(self.product.buy_price, self.Decimal('11.50'))  # Supplier 10 +15%
        self.assertEqual(self.product.cost_source, 'supplier')

    def test_indirect_cycle_does_not_inflate_cost(self):
        from .models import Product
        other = Product.objects.create(name='Y', has_bom=True, sale_price=0)
        bom_x = self.BOM.objects.create(product=self.product, name='BX')
        self.BOMIngredient.objects.create(bom=bom_x, material=other, quantity=2)
        bom_y = self.BOM.objects.create(product=other, name='BY')
        self.BOMIngredient.objects.create(bom=bom_y, material=self.product, quantity=2)
        for _ in range(5):
            other.refresh_from_db()
            other.recalc_cost_and_price()
            self.recalc_times(1)
        self.assertEqual(self.product.buy_price, self.Decimal('11.50'))

    def test_normal_bom_still_used(self):
        from .models import Product
        raw = Product.objects.create(name='R', buy_price=self.Decimal('20'), sale_price=0)
        bom = self.BOM.objects.create(product=self.product, name='B')
        self.BOMIngredient.objects.create(bom=bom, material=raw, quantity=1)
        self.recalc_times(3)
        self.assertEqual(self.product.buy_price, self.Decimal('20.00'))
        self.assertEqual(self.product.cost_source, 'bom')

    def test_inflated_price_resets_when_no_other_cost(self):
        # ไม่มีราคา Supplier และสูตรเดียวที่มีคือสูตรที่ใช้ตัวเอง (ห่วงตากผ้า 2.1 = ตัวเอง x1 + ลาเบล)
        from .models import Product
        product = Product.objects.create(name='H', has_bom=True, sale_price=0)
        label = Product.objects.create(name='L', buy_price=self.Decimal('0.50'), sale_price=0)
        bom = self.BOM.objects.create(product=product, name='H1')
        self.BOMIngredient.objects.create(bom=bom, material=product, quantity=1)
        self.BOMIngredient.objects.create(bom=bom, material=label, quantity=1)
        Product.objects.filter(pk=product.pk).update(
            buy_price=self.Decimal('9999999'), sale_price=self.Decimal('9999999'), cost_source='bom')
        product.refresh_from_db()
        product.recalc_cost_and_price()
        product.refresh_from_db()
        self.assertEqual(product.buy_price, 0)
        self.assertEqual(product.sale_price, 0)
        self.assertEqual(product.cost_source, 'supplier')


class ConfirmDraftSalesOrderTests(TestCase):
    """SO ร่าง -> ยืนยัน อัตโนมัติตั้งแต่วันรุ่งขึ้นของวันที่ใบ (ไม่แตะใบวันนี้/สถานะอื่น)"""

    def test_confirms_only_drafts_before_today(self):
        from . import models
        customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0')
        today = datetime.date(2026, 10, 8)
        old_draft = SalesOrder.objects.create(customer=customer, order_date=today - datetime.timedelta(days=1))
        new_draft = SalesOrder.objects.create(customer=customer, order_date=today)
        cancelled = SalesOrder.objects.create(customer=customer, order_date=today - datetime.timedelta(days=5))
        SalesOrder.objects.filter(pk=cancelled.pk).update(status='Cancelled')
        models._drafts_confirmed_on = None
        self.assertEqual(models.confirm_draft_sales_orders(today), 1)
        statuses = dict(SalesOrder.objects.values_list('pk', 'status'))
        self.assertEqual(statuses[old_draft.pk], 'Confirmed')
        self.assertEqual(statuses[new_draft.pk], 'Draft')
        self.assertEqual(statuses[cancelled.pk], 'Cancelled')


class PurchaseCurrencyTests(TestCase):
    """ราคา Supplier / ใบสั่งซื้อ / การจ่ายเงิน สกุลต่างประเทศ: ต้นทุนและสมุดบัญชีเป็นบาท = ยอด x เรท"""

    def setUp(self):
        from decimal import Decimal
        from .models import Product, ProductSupplier, PurchaseOrder, Supplier
        self.D = Decimal
        self.cn = Supplier.objects.create(company_name='CN', contact_person='P', address='A', phone='0',
                                          type='International')
        self.th = Supplier.objects.create(company_name='TH', contact_person='P', address='A', phone='0')
        self.product = Product.objects.create(name='X', sale_price=0)
        ProductSupplier.objects.create(product=self.product, supplier=self.cn, latest_buy_price=Decimal('10'),
                                       currency='RMB', exchange_rate=Decimal('5.2'))
        ProductSupplier.objects.create(product=self.product, supplier=self.th, latest_buy_price=Decimal('50'),
                                       currency='THB', exchange_rate=Decimal('9'))
        self.po = PurchaseOrder.objects.create(supplier=self.cn, currency='RMB', exchange_rate=Decimal('5'))

    def test_cost_compares_supplier_prices_in_baht(self):
        from .models import ProductSupplier
        self.product.refresh_from_db()
        self.assertEqual(ProductSupplier.objects.get(supplier=self.th).exchange_rate, 1)  # บาท = เรท 1
        self.assertEqual(self.product.auto_cost, self.D('59.80'))  # RMB 10 x 5.2 = 52 > 50 -> +15%

    def test_po_item_price_and_payment_ledger_in_baht(self):
        from .models import BankTransaction, PurchaseItem, PurchasePaymentLog
        PurchaseItem.objects.create(purchase_order=self.po, product=self.product, quantity_unit=100, unit_price=0)
        self.assertEqual(self.po.items.get().unit_price, self.D('10.00'))  # ราคา Supplier สกุลเดียวกับใบ
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):  # สกุลต่างประเทศ ไม่กรอกเรท = บันทึกไม่ได้ (ไม่ใช้เรทของใบแทน)
            PurchasePaymentLog.objects.create(purchase_order=self.po, amount=self.D('400'))
        pay_default = PurchasePaymentLog.objects.create(purchase_order=self.po, amount=self.D('400'),
                                                        exchange_rate=self.D('5'))
        pay_custom = PurchasePaymentLog.objects.create(purchase_order=self.po, amount=self.D('100'),
                                                       exchange_rate=self.D('5.3'))
        amounts = dict(BankTransaction.objects.filter(purchase_payment__isnull=False)
                       .values_list('purchase_payment_id', 'amount'))
        self.assertEqual(amounts[pay_default.pk], self.D('-2000'))
        self.assertEqual(amounts[pay_custom.pk], self.D('-530'))
        self.po.refresh_from_db()
        self.assertEqual(self.po.payment_status, 'Partial')  # เทียบยอดเป็น RMB: จ่าย 500 จาก 1,000
        self.assertEqual(self.po.balance_due, self.D('500'))

    def test_item_price_converted_when_supplier_price_in_other_currency(self):
        from .models import PurchaseItem, PurchaseOrder
        po_usd = PurchaseOrder.objects.create(supplier=self.th, currency='USD', exchange_rate=self.D('35'))
        PurchaseItem.objects.create(purchase_order=po_usd, product=self.product, quantity_unit=1, unit_price=0)
        self.assertEqual(po_usd.items.get().unit_price, self.D('1.4286'))  # 50 บาท / 35

    def test_currency_warnings_and_missing_rate(self):
        from .admin import PurchaseOrderAdminForm
        from .models import Product, ProductSupplier, po_currency_warnings
        thb_item = Product.objects.create(name='Y', sale_price=0)
        ProductSupplier.objects.create(product=thb_item, supplier=self.cn, latest_buy_price=self.D('30'))
        self.assertEqual(po_currency_warnings('RMB', self.cn.pk, [self.product.pk]), [])
        self.assertIn('หลายสกุลเงิน', po_currency_warnings('RMB', self.cn.pk, [self.product.pk, thb_item.pk])[0])
        self.assertIn('แต่ใบสั่งซื้อเป็น', po_currency_warnings('USD', self.cn.pk, [self.product.pk])[0])
        base = {'supplier': self.cn.pk, 'order_date': '2026-10-08', 'vat_percent': '0', 'invoice_no_supplier': '',
                'status': 'Pending', 'payment_status': 'Unpaid'}
        form = PurchaseOrderAdminForm(data={**base, 'currency': 'RMB', 'exchange_rate': ''})
        self.assertFalse(form.is_valid())
        self.assertIn('exchange_rate', form.errors)
        form = PurchaseOrderAdminForm(data={**base, 'currency': 'RMB', 'exchange_rate': '5.1'})
        self.assertTrue(form.is_valid(), form.errors)
        form = PurchaseOrderAdminForm(data={**base, 'currency': 'THB', 'exchange_rate': ''})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['exchange_rate'], 1)

    @override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                                 'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
    def test_settle_action_rejects_mixed_currency_and_uses_entered_rate(self):
        import datetime
        from django.contrib.auth.models import User
        from django.test import Client
        from .models import BankTransaction, PurchaseItem, PurchaseOrder, PurchasePaymentLog
        user = User.objects.create_superuser('admin', 'a@a.a', 'x')
        client = Client()
        client.force_login(user)
        PurchaseItem.objects.create(purchase_order=self.po, product=self.product, quantity_unit=100, unit_price=self.D('10'))
        po_thb = PurchaseOrder.objects.create(supplier=self.th)
        PurchaseItem.objects.create(purchase_order=po_thb, product=self.product, quantity_unit=1, unit_price=self.D('50'))
        url = '/admin/stocks/financereport/'
        data = {'action': 'settle_and_close_orders', 'apply': '1', 'payment_date': datetime.date(2026, 10, 8)}
        client.post(url, {**data, '_selected_action': [self.po.pk, po_thb.pk]}, HTTP_HOST='localhost')
        self.assertFalse(PurchasePaymentLog.objects.exists())  # คนละสกุลเงิน จ่ายรวมไม่ได้
        client.post(url, {**data, '_selected_action': [self.po.pk]}, HTTP_HOST='localhost')
        self.assertFalse(PurchasePaymentLog.objects.exists())  # RMB ไม่กรอกเรท จ่ายไม่ได้
        client.post(url, {**data, '_selected_action': [self.po.pk], 'exchange_rate': '5.3'}, HTTP_HOST='localhost')
        pay = PurchasePaymentLog.objects.get()
        self.assertEqual((pay.amount, pay.exchange_rate), (self.D('1000'), self.D('5.3')))
        self.assertEqual(BankTransaction.objects.get(purchase_payment=pay).amount, self.D('-5300'))


class ReceivePaymentActionTests(TestCase):
    """A1/A2 action รับเงินตามยอดค้าง: มีคอลัมน์ยอดค้างชำระ + กรอกยอดที่จะรับเองได้ (ค่าเริ่มต้น = ยอดค้าง)"""

    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth.models import User
        from .models import BankAccount
        self.Decimal = Decimal
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B')
        customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0')
        so = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 9, 1))
        self.receipt = SalesReceipt.objects.create(sales_order=so, shipped_date=datetime.date(2026, 9, 21),
                                                   due_date=datetime.date(2026, 11, 2))
        SalesReceipt.objects.filter(pk=self.receipt.pk).update(grand_total=Decimal('1000'))
        self.url = '/admin/stocks/salesreceipt/'

    def post(self, amount=None, apply=True):
        data = {'action': 'receive_payment', '_selected_action': [self.receipt.pk]}
        if apply:
            data.update({'apply': '1', 'bank_account': self.bank.pk, 'payment_date': '2026-10-09'})
            if amount is not None:
                data[f'amount_{self.receipt.pk}'] = amount
        return self.client.post(self.url, data)

    def payments(self):
        from .models import SalesPayment
        return list(SalesPayment.objects.filter(receipt=self.receipt).values_list('amount', flat=True))

    def test_confirm_page_shows_outstanding_and_default_input(self):
        resp = self.post(apply=False)
        self.assertContains(resp, 'ยอดค้างชำระ')
        self.assertContains(resp, f'name="amount_{self.receipt.pk}"')
        self.assertContains(resp, 'value="1,000.00"')

    def test_partial_amount(self):
        self.assertEqual(self.post('400.50').status_code, 302)
        self.assertEqual(self.payments(), [self.Decimal('400.50')])

    def test_comma_amount(self):
        self.post('1,000.00')
        self.assertEqual(self.payments(), [self.Decimal('1000.00')])

    def test_bad_inputs_rerender_without_saving(self):
        for bad in ['abc', '-5', '1000.01', '1.234', 'NaN', 'Infinity', '1e999', '-1e999', '1e-999']:
            resp = self.post(bad)
            self.assertEqual(resp.status_code, 200, bad)
            self.assertContains(resp, 'ยอดที่จะรับไม่ถูกต้อง')
        self.assertEqual(self.payments(), [])

    def test_blank_or_zero_skips(self):
        for v in ['', '0']:
            self.assertEqual(self.post(v).status_code, 302)
        self.assertEqual(self.payments(), [])

    def test_multiple_receipts_merge_into_one_bank_row(self):
        from .models import BankTransaction, SalesPayment
        second = SalesReceipt.objects.create(sales_order=self.receipt.sales_order,
                                             shipped_date=datetime.date(2026, 9, 22))
        SalesReceipt.objects.filter(pk=second.pk).update(grand_total=self.Decimal('500'))
        self.client.post(self.url, {
            'action': 'receive_payment', '_selected_action': [self.receipt.pk, second.pk], 'apply': '1',
            'bank_account': self.bank.pk, 'payment_date': '2026-10-09',
            f'amount_{self.receipt.pk}': '300', f'amount_{second.pk}': '500'})
        refs = set(SalesPayment.objects.values_list('batch_ref', flat=True))
        self.assertEqual(len(refs), 1)
        self.assertNotEqual(refs, {''})
        rows = BankTransaction.objects.filter(bank_account=self.bank)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().amount, self.Decimal('800'))


class PayPurchaseActionTests(TestCase):
    """A3 action ชำระ: แยกราย PO + ยอดของใบ/ยอดค้างจ่าย/ยอดที่จะจ่าย (แก้ได้) + เรทกรอกครั้งเดียว ห้ามปนสกุลเงิน"""

    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth.models import User
        from .models import BankAccount, Product, PurchaseItem, PurchaseOrder, Supplier
        self.Decimal = Decimal
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B', is_default=True)
        self.supplier = Supplier.objects.create(company_name='S', contact_person='P', address='A', phone='0')
        self.product = Product.objects.create(name='X', sale_price=0)
        self.PurchaseOrder, self.PurchaseItem = PurchaseOrder, PurchaseItem
        self.url = '/admin/stocks/financereport/'

    def make_po(self, total, currency='THB', rate='1'):
        po = self.PurchaseOrder.objects.create(supplier=self.supplier, currency=currency,
                                               exchange_rate=self.Decimal(rate), vat_percent=0)
        item = self.PurchaseItem.objects.create(purchase_order=po, product=self.product, quantity_ordered=1)
        self.PurchaseItem.objects.filter(pk=item.pk).update(unit_price=self.Decimal(total))
        return po

    def post(self, pos, amounts=None, apply=True, **extra):
        data = {'action': 'settle_and_close_orders', '_selected_action': [p.pk for p in pos]}
        if apply:
            data.update({'apply': '1', 'bank_account': self.bank.pk, 'payment_date': '2026-10-09', **extra})
            for po, amount in (amounts or {}).items():
                data[f'amount_{po.pk}'] = amount
        return self.client.post(self.url, data)

    def paid(self, po):
        return list(po.payment_logs.values_list('amount', flat=True))

    def test_confirm_page_lists_each_po(self):
        a, b = self.make_po('1000'), self.make_po('250.50')
        resp = self.post([a, b], apply=False)
        for text in ('ยอดของใบ', 'ยอดค้างจ่าย', 'ยอดที่จะจ่าย', a.po_number, b.po_number,
                     'type="date" name="payment_date"', 'วันที่จ่ายเงิน',
                     f'name="amount_{a.pk}"', 'value="1,000.00"', 'value="250.50"'):
            self.assertContains(resp, text)

    def test_partial_and_skip_per_po(self):
        from .models import BankTransaction
        a, b, c = self.make_po('1000'), self.make_po('500'), self.make_po('300')
        resp = self.post([a, b, c], {a: '400', b: '500', c: ''})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.paid(a), [self.Decimal('400')])
        self.assertEqual(self.paid(b), [self.Decimal('500')])
        self.assertEqual(self.paid(c), [])
        a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((a.payment_status, b.payment_status, c.payment_status), ('Partial', 'Paid', 'Unpaid'))
        rows = BankTransaction.objects.filter(bank_account=self.bank)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().amount, self.Decimal('-900'))
        # รอบต่อไป: ยอดค้างจ่ายของใบ a = 600
        self.assertContains(self.post([a], apply=False), 'value="600.00"')

    def test_bad_inputs_rerender_without_saving(self):
        a = self.make_po('1000')
        for bad in ['abc', '-5', '1000.01', '1.234', 'NaN', '1e999']:
            resp = self.post([a], {a: bad})
            self.assertEqual(resp.status_code, 200, bad)
            self.assertContains(resp, 'ยอดที่จะจ่ายไม่ถูกต้อง')
        self.assertEqual(self.paid(a), [])

    def test_mixed_currency_blocked(self):
        a, b = self.make_po('1000'), self.make_po('100', 'CNY', '5')
        resp = self.post([a, b], apply=False)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.paid(a) + self.paid(b), [])

    def test_foreign_currency_needs_rate_and_books_thb(self):
        from .models import BankTransaction
        a, b = self.make_po('100', 'CNY', '5'), self.make_po('50', 'CNY', '5')
        resp = self.post([a, b], {a: '100', b: '20'})
        self.assertEqual(resp.status_code, 200)  # ไม่กรอกเรท
        self.assertEqual(self.paid(a), [])
        self.post([a, b], {a: '100', b: '20'}, exchange_rate='5.1')
        self.assertEqual(self.paid(a), [self.Decimal('100')])
        self.assertEqual(self.paid(b), [self.Decimal('20')])
        self.assertEqual(BankTransaction.objects.get(bank_account=self.bank).amount, self.Decimal('-612'))

    def test_action_label(self):
        self.make_po('10')
        resp = self.client.get(self.url)
        self.assertContains(resp, 'ชำระเงิน (Payment)')
        self.assertNotContains(resp, 'ชำระครบ/ปิดยอด')


class IncomeReportActionsTests(TestCase):
    def test_a4_has_no_full_settle_action(self):
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        resp = self.client.get('/admin/stocks/incomereport/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'ชำระครบ/ปิดยอด')
        self.assertContains(resp, 'ปิดยอดกรณีพิเศษ')


class BankTxnChargeTests(TestCase):
    """M2: ค่าธรรมเนียมโอนของรายการบันทึกเอง + หน้ารายละเอียดรับ/จ่ายจาก SO-PO-แฟคตอริ่ง (เดี่ยว/รวม)
    ค่าธรรมเนียม/ค่าอื่นๆ ลงสมุดเป็นแถวเงินออกแยก (source CHARGE) ตามสมุด/วันที่ของแถวแม่"""

    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth.models import User
        from .models import BankAccount
        self.D = Decimal
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B', is_default=True, opening_date=datetime.date(2026, 1, 1))
        self.customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0')
        so = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 9, 1))
        self.so = SalesOrder.objects.get(pk=so.pk)  # อ่านจาก DB (vat_percent เป็น Decimal)
        self.receipt = SalesReceipt.objects.create(sales_order=self.so, shipped_date=datetime.date(2026, 9, 21),
                                                   due_date=datetime.date(2026, 11, 2))

    def pay(self, amount, **kw):
        from .models import SalesPayment
        kw.setdefault('bank_account', self.bank)
        return SalesPayment.objects.create(order=self.so, receipt=self.receipt, amount=self.D(amount),
                                           payment_date=datetime.date(2026, 10, 9), **kw)

    def charges(self, parent):
        return sorted((c.charge_kind, c.amount) for c in parent.charge_rows.all())

    def detail(self, txn, **post):
        url = f'/admin/stocks/banktransaction/{txn.pk}/detail/'
        return self.client.post(url, post) if post else self.client.get(url)

    def test_manual_fee_books_extra_out_row(self):
        from .models import BankTransaction
        data = {'bank_account': self.bank.pk, 'txn_date': '2026-10-09', 'direction': 'OUT', 'amount': '1000',
                'charge_fee': '15.50', 'description': 'ค่าเช่า'}
        resp = self.client.post('/admin/stocks/banktransaction/add/', data)
        self.assertEqual(resp.status_code, 302)
        parent = BankTransaction.objects.get(source_type='MANUAL')
        self.assertEqual(parent.amount, self.D('-1000'))
        self.assertEqual(self.charges(parent), [('FEE', self.D('-15.50'))])
        self.assertEqual(self.bank.current_balance, self.D('-1015.50'))
        # แก้เป็นว่าง = ไม่มีค่าธรรมเนียม -> แถวค่าธรรมเนียมหาย
        data['charge_fee'] = ''
        self.client.post(f'/admin/stocks/banktransaction/{parent.pk}/change/', data)
        self.assertEqual(self.charges(parent), [])

    def test_manual_fee_rejects_bad_values(self):
        from .models import BankTransaction
        for bad in ['1.234', '-1']:
            resp = self.client.post('/admin/stocks/banktransaction/add/', {
                'bank_account': self.bank.pk, 'txn_date': '2026-10-09', 'direction': 'IN', 'amount': '10',
                'charge_fee': bad})
            self.assertEqual(resp.status_code, 200, bad)
        self.assertFalse(BankTransaction.objects.exists())

    def test_delete_manual_row_with_fee(self):
        from .models import BankTransaction
        parent = BankTransaction.objects.create(bank_account=self.bank, amount=self.D('-100'),
                                                charge_fee=self.D('5'))
        resp = self.client.post(f'/admin/stocks/banktransaction/{parent.pk}/delete/', {'post': 'yes'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(BankTransaction.objects.exists())

    def test_single_sales_payment_detail_and_charges(self):
        p = self.pay('1000')
        txn = p.bank_txn
        self.assertTrue(txn.has_detail)
        resp = self.detail(txn)
        self.assertContains(resp, self.receipt.receipt_number)
        self.assertContains(resp, 'name="charge_fee"')
        self.assertContains(resp, 'value="0.00"')
        resp = self.detail(txn, charge_fee='10', charge_other_label='ค่าส่งเอกสาร', charge_other='5',
                           charge_currency='USD', charge_rate='35')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.charges(txn), [('FEE', self.D('-350')), ('OTHER', self.D('-175'))])
        resp = self.detail(txn)
        self.assertContains(resp, 'ค่าส่งเอกสาร')
        self.assertContains(resp, 'ยอดรับสุทธิ')
        self.assertContains(resp, '475.00')
        # แก้ที่ต้นทาง (ย้ายวันที่) -> แถวค่าธรรมเนียมตามไป
        p.payment_date = datetime.date(2026, 10, 12)
        p.save()
        txn.refresh_from_db()
        self.assertEqual(set(txn.charge_rows.values_list('txn_date', flat=True)), {datetime.date(2026, 10, 12)})

    def test_charge_input_errors(self):
        txn = self.pay('1000').bank_txn
        for post in ({'charge_fee': '1.234'}, {'charge_fee': 'abc'}, {'charge_other': '5'},
                     {'charge_fee': '1', 'charge_currency': 'USD', 'charge_rate': ''}):
            resp = self.detail(txn, **post)
            self.assertEqual(resp.status_code, 200, post)
        self.assertEqual(self.charges(txn), [])

    def test_batch_detail_and_charges_survive_rebuild_and_move(self):
        from .models import BankAccount, BankTransaction
        p1 = self.pay('300', batch_ref='abc')
        self.pay('500', batch_ref='abc')
        txn = BankTransaction.objects.get(batch_ref='abc')
        self.assertEqual(txn.amount, self.D('800'))
        self.detail(txn, charge_fee='25')
        self.assertEqual(self.charges(txn), [('FEE', self.D('-25'))])
        p1.amount = self.D('200')
        p1.save()  # rebuild_payment_batch แก้ยอดแถวเดิม
        txn.refresh_from_db()
        self.assertEqual(txn.amount, self.D('700'))
        self.assertEqual(self.charges(txn), [('FEE', self.D('-25'))])
        other = BankAccount.objects.create(name='K')
        self.client.post('/admin/stocks/banktransaction/', {
            'action': 'assign_bank_account', '_selected_action': [txn.pk], 'apply': '1', 'bank_account': other.pk})
        self.assertEqual(set(txn.charge_rows.values_list('bank_account', flat=True)), {other.pk})
        # ลิงก์แบบเดิมของรายการรวม -> หน้ารายละเอียด
        resp = self.client.get(f'/admin/stocks/banktransaction/batch/abc/?account={other.pk}&date=2026-10-09')
        self.assertRedirects(resp, f'/admin/stocks/banktransaction/{txn.pk}/detail/', fetch_redirect_response=False)

    def test_purchase_payment_fee_is_paid_on_top(self):
        from .models import PurchaseOrder, PurchasePaymentLog, Supplier
        supplier = Supplier.objects.create(company_name='S', contact_person='P', address='A', phone='0')
        po = PurchaseOrder.objects.create(supplier=supplier, vat_percent=0)
        log = PurchasePaymentLog.objects.create(purchase_order=po, amount=self.D('1000'), bank_account=self.bank,
                                                payment_date=datetime.date(2026, 10, 9))
        txn = log.bank_txn
        self.detail(txn, charge_fee='30')
        resp = self.detail(txn)
        self.assertContains(resp, po.po_number)
        self.assertContains(resp, 'ยอดจ่ายรวมค่าธรรมเนียม')
        self.assertContains(resp, '1,030.00')
        self.assertEqual(self.charges(txn), [('FEE', self.D('-30'))])

    def test_factoring_transfer_row_lists_documents(self):
        from .models import BankAccount, BankTransaction
        fx = BankAccount.objects.create(name='FX', account_type='FACTORING', linked_account=self.bank,
                                        advance_percent=80, factoring_interest_rate=0)
        self.pay('1000', bank_account=fx)  # รับเงินปกติเข้าแฟคตอริ่ง -> โอนต่อเข้าบัญชีที่ผูก
        txn = BankTransaction.objects.get(bank_account=self.bank, source_type='FACTORING')
        self.assertTrue(txn.has_detail)
        resp = self.detail(txn)
        self.assertContains(resp, self.so.so_number)
        self.assertContains(resp, 'ไม่ได้ขายแฟคตอริ่ง')
        self.detail(txn, charge_fee='12')
        self.assertEqual(self.charges(txn), [('FEE', self.D('-12'))])

    def test_factoring_sell_twice_does_not_duplicate(self):
        # กดยืนยันขายแฟคตอริ่งซ้ำ (ฟอร์มถูกส่ง 2 ครั้ง) -> ครั้งที่ 2 ไม่สร้างแถวเบิก/ส่วนที่เหลือซ้ำ
        from .models import BankAccount, SalesPayment
        fx = BankAccount.objects.create(name='FX', account_type='FACTORING', linked_account=self.bank,
                                        advance_percent=80, factoring_interest_rate=0)
        Customer.objects.filter(pk=self.customer.pk).update(receiving_account=fx)
        SalesReceipt.objects.filter(pk=self.receipt.pk).update(grand_total=self.D('1000'))
        data = {'action': 'sell_factoring_by_receipt', '_selected_action': [self.receipt.pk], 'apply': '1',
                'advance_date': '2026-10-16'}
        for _ in range(2):
            self.assertEqual(self.client.post('/admin/stocks/salesreceipt/', data).status_code, 302)
        roles = sorted(SalesPayment.objects.filter(receipt=self.receipt).values_list('factoring_role', flat=True))
        self.assertEqual(roles, ['ADVANCE', 'REMAINDER'])

    def test_factoring_transfer_detail_shows_rebate_deduction(self):
        # ยอดโอนส่วนที่เหลือถูกหัก Rebate -> หน้ารายละเอียดแสดงยอดเต็มของใบ + บรรทัดหัก Rebate (รวม = ยอดในสมุด)
        from .models import BankAccount, BankTransaction, SalesPayment
        fx = BankAccount.objects.create(name='FX', account_type='FACTORING', linked_account=self.bank,
                                        advance_percent=80, factoring_interest_rate=0)
        Customer.objects.filter(pk=self.customer.pk).update(receiving_account=fx)
        SalesReceipt.objects.filter(pk=self.receipt.pk).update(grand_total=self.D('1000'))
        self.client.post('/admin/stocks/salesreceipt/', {
            'action': 'sell_factoring_by_receipt', '_selected_action': [self.receipt.pk], 'apply': '1',
            'advance_date': '2026-10-16'})
        rem = SalesPayment.objects.get(receipt=self.receipt, factoring_role='REMAINDER')
        SalesPayment.objects.create(order=self.so, amount=self.D('-50'), deduction_kind='REBATE',
                                    payment_date=rem.factoring_customer_paid_date, bank_account=self.bank)
        rem.refresh_from_db()
        self.assertEqual(rem.factoring_net, rem.amount - self.D('50'))
        txn = BankTransaction.objects.get(bank_account=self.bank, source_type='FACTORING',
                                          txn_date=rem.payment_date)
        resp = self.detail(txn)
        self.assertContains(resp, 'หัก DC/Rebate/ลดหนี้ รอบ')
        self.assertContains(resp, 'Rebate 50.00')
        self.assertContains(resp, f'{rem.amount:,.2f}')
        self.assertEqual(resp.context['total'], txn.amount)
        # ใบแจ้งรายละเอียดการชำระหนี้: ตัวเลข Rebate กดดูรายการที่มาของยอด (พิมพ์ได้)
        settle = self.client.get(f'/admin/stocks/bankaccount/{fx.pk}/factoring-settle/{rem.payment_date.isoformat()}/')
        month = rem.factoring_customer_paid_date.replace(day=1)
        link = (f'/admin/stocks/bankaccount/{fx.pk}/factoring-deduct/{self.customer.pk}/{month.isoformat()}/REBATE/'
                f'?day={rem.payment_date.isoformat()}')
        self.assertContains(settle, f'Rebate <a class="drill" href="{link}">50.00</a>', html=False)
        drill = self.client.get(link)
        self.assertContains(drill, 'รายละเอียดหัก Rebate')
        self.assertContains(drill, self.so.so_number)
        self.assertContains(drill, 'พิมพ์')
        self.assertEqual(drill.context['detail']['total'], self.D('50'))
        self.assertEqual(self.client.get(link.replace('REBATE/', 'XX/')).status_code, 404)
        self.assertEqual(self.client.get(link.replace(month.isoformat(), 'bad')).status_code, 404)
        self.assertEqual(self.client.get(link.replace('?day=', '?day=x')).status_code, 404)
        # กล่องปรับยอดท้ายหน้า: บันทึกแล้วเด้งกลับหน้าเดิม ยอดสุทธิ + ใบแจ้งชำระหนี้อัปเดต
        resp = self.client.post(link, {'adjustment': '-20'})
        self.assertRedirects(resp, link, fetch_redirect_response=False)
        drill = self.client.get(link)
        self.assertEqual(drill.context['net'], self.D('30'))
        self.assertContains(drill, 'value="-20"')
        self.assertContains(self.client.get(f'/admin/stocks/bankaccount/{fx.pk}/factoring-settle/'
                                            f'{rem.payment_date.isoformat()}/'), 'ปรับยอด Rebate -20.00')
        rem.refresh_from_db()
        self.assertEqual(rem.factoring_net, rem.amount - self.D('30'))
        for bad in ('abc', '1.23456', '1e999', '9' * 30):  # ค่าผิด -> แสดง error ไม่ 500 ไม่บันทึก
            resp = self.client.post(link, {'adjustment': bad})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.context['net'], self.D('30'))
        self.assertEqual(self.client.post(link, {'adjustment': ''}).status_code, 302)  # ว่าง = ล้างยอดปรับ
        self.assertEqual(self.client.get(link).context['net'], self.D('50'))
        # ปรับยอด -20 (ลูกค้าหักจริงน้อยกว่า) -> ยอดหักรวม 30, คำอธิบายต่อท้าย "ปรับยอด Rebate -20.00"
        from .models import set_deduction_adjustment
        month = rem.factoring_customer_paid_date.replace(day=1)
        set_deduction_adjustment(self.customer.pk, month, 'REBATE', self.D('-20'))
        rem.refresh_from_db()
        self.assertEqual(rem.factoring_net, rem.amount - self.D('30'))
        lump = BankTransaction.objects.get(reference='หัก DC/Rebate/ลดหนี้')
        self.assertEqual(lump.amount, self.D('-30'))
        self.assertIn('Rebate 50.00', lump.description)
        self.assertIn('ปรับยอด Rebate -20.00', lump.description)
        set_deduction_adjustment(self.customer.pk, month, 'REBATE', 0)  # 0 = ลบยอดปรับ
        rem.refresh_from_db()
        self.assertEqual(rem.factoring_net, rem.amount - self.D('50'))


class SubmitOnceTests(TestCase):
    """ฟอร์มเดิม (รหัส _once เดียวกัน) ถูกส่งซ้ำ -> บันทึกครั้งเดียว / ครั้งแรกไม่ได้บันทึก -> ส่งใหม่ได้"""

    def setUp(self):
        from django.contrib.auth.models import User
        from .models import BankAccount
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B', is_default=True)
        self.url = '/admin/stocks/banktransaction/add/'

    def data(self, amount='100', token='t1'):
        return {'bank_account': self.bank.pk, 'txn_date': '2026-10-09', 'direction': 'OUT', 'amount': amount,
                '_once': token}

    def test_same_token_saves_once(self):
        from .models import BankTransaction
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        resp = self.client.post(self.url, self.data(), follow=True)
        self.assertContains(resp, 'ได้รับคำสั่งนี้ซ้ำ')
        self.assertEqual(BankTransaction.objects.count(), 1)
        # รหัสใหม่ (โหลดหน้าใหม่) = บันทึกได้ตามปกติ
        self.client.post(self.url, self.data(token='t2'))
        self.assertEqual(BankTransaction.objects.count(), 2)

    def test_failed_first_submit_can_resend(self):
        from .models import BankTransaction
        self.assertEqual(self.client.post(self.url, self.data(amount='-5')).status_code, 200)  # กรอกผิด
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 302)
        self.assertEqual(BankTransaction.objects.count(), 1)

    def test_script_on_admin_pages(self):
        self.assertContains(self.client.get('/admin/stocks/banktransaction/'), 'submit_once')


class ShipmentAccountingReceivePaymentTests(TestCase):
    """A5 action รับเงินตามยอดค้าง = ขั้นตอนเดียวกับ A1/A2 (รับเงินของใบ IV ของรายการส่งของที่ติ๊ก)"""

    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth.models import User
        from django.utils import timezone
        from .models import BankAccount, Product, SalesDeliveryLog
        self.D = Decimal
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B')
        customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0',
                                           vat=Decimal('7'))
        self.so = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 9, 1),
                                            vat_percent=Decimal('7'))
        product = Product.objects.create(name='X', sale_price=0)
        shipped = timezone.make_aware(datetime.datetime(2026, 9, 21, 10, 0))
        self.logs = [SalesDeliveryLog.objects.create(sales_order=self.so, product=product, quantity_shipped=q,
                                                     shipped_date=shipped) for q in (1, 2)]
        self.receipt = SalesReceipt.objects.filter(sales_order=self.so, shipped_date=datetime.date(2026, 9, 21)).first()
        if self.receipt is None:
            self.receipt = SalesReceipt.objects.create(sales_order=self.so, shipped_date=datetime.date(2026, 9, 21))
        SalesReceipt.objects.filter(pk=self.receipt.pk).update(grand_total=Decimal('1000'))
        self.url = '/admin/stocks/shipmentaccounting/'

    def test_search_minus_excludes_own_iv_only(self):
        from django.utils import timezone
        from .models import Product, SalesDeliveryLog
        other_day = SalesDeliveryLog.objects.create(
            sales_order=self.so, product=Product.objects.create(name='Y', sale_price=0), quantity_shipped=1,
            shipped_date=timezone.make_aware(datetime.datetime(2026, 9, 22, 10, 0)))
        iv = self.receipt.receipt_number
        resp = self.client.get(self.url, {'q': f'-{iv}'})
        self.assertEqual(resp.status_code, 200)
        shown = {o.pk for o in resp.context['cl'].result_list}
        # แถวของ IV นั้นหลุด แต่วันส่งอื่นของ SO เดียวกัน (IV คนละใบ) ยังอยู่
        self.assertEqual(shown, {other_day.pk})
        # ผสมกับคำค้นปกติ + select all (select_across) ใช้ชุดเดียวกัน
        resp = self.client.get(self.url, {'q': f'{self.so.so_number} -{iv}'})
        self.assertEqual({o.pk for o in resp.context['cl'].result_list}, {other_day.pk})
        for q in ('-', '- -', '-zzz-not-found'):
            self.assertEqual(self.client.get(self.url, {'q': q}).status_code, 200)

    def test_confirm_rebate_bulk_resyncs_once_and_moves_month(self):
        from unittest import mock
        from .models import SalesDeliveryLog, SalesPayment
        SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs]).update(rebate_amount=self.D('10'))
        this_month = datetime.date.today().replace(day=1)
        last_month = (this_month - datetime.timedelta(days=1)).replace(day=1)

        def post(month):
            return self.client.post(self.url, {'action': 'confirm_rebate_only', 'apply': '1',
                                               'month': month.isoformat(),
                                               '_selected_action': [l.pk for l in self.logs]})
        with mock.patch('stocks.models.resync_factoring_month') as resync:
            self.assertEqual(post(last_month).status_code, 302)
        resync.assert_called_once()  # 2 แถว แต่คำนวณเดือนนั้นครั้งเดียว
        rows = SalesPayment.objects.filter(deduction_kind='REBATE', deduction_log__in=self.logs)
        self.assertEqual(rows.count(), 2)
        self.assertEqual({r.deduct_month for r in rows}, {last_month})
        self.assertTrue(all(SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs])
                            .values_list('is_rebate_confirmed', flat=True)))
        # เลือกเดือนใหม่ = ย้ายแถวเดิม (ไม่สร้างซ้ำ) และคำนวณทั้งเดือนเดิม + เดือนใหม่
        with mock.patch('stocks.models.resync_factoring_month') as resync:
            self.assertEqual(post(this_month).status_code, 302)
        self.assertEqual({c.args[1] for c in resync.call_args_list}, {last_month, this_month})
        self.assertEqual(rows.all().count(), 2)
        self.assertEqual({r.deduct_month for r in rows.all()}, {this_month})

    def test_bulk_confirm_ledger_and_status_match_single_save(self):
        # ยืนยันเป็นชุด (bulk_create/bulk_update) ต้องได้แถวหัก + สมุดบัญชี + สถานะ SO เหมือนบันทึกทีละแถว
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from .models import BankAccount, BankTransaction, SalesDeliveryLog, SalesPayment
        BankAccount.objects.filter(pk=self.bank.pk).update(is_default=True)
        SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs]).update(dc_amount=self.D('10.555'))
        data = {'action': 'confirm_dc_only', 'apply': '1', 'month': '2026-11-01',
                '_selected_action': [l.pk for l in self.logs]}
        with CaptureQueriesContext(connection) as q:
            self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertLess(len(q.captured_queries), 80)
        rows = SalesPayment.objects.filter(deduction_kind='DC').order_by('id')
        self.assertEqual([(r.amount, r.deduct_month, r.bank_account_id) for r in rows],
                         [(self.D('-10.56'), datetime.date(2026, 11, 1), self.bank.pk)] * 2)
        # ที่มาของยอดหัก DC รอบเดือน (กดจากใบแจ้งชำระหนี้แฟคตอริ่ง) = รายการ IV ของรายการส่งของ
        from .models import factoring_deduction_detail
        detail = factoring_deduction_detail(self.so.customer_id, datetime.date(2026, 11, 1), 'DC')
        self.assertEqual(detail['total'], self.D('21.12'))
        ivs = set(SalesReceipt.objects.filter(sales_order=self.so, is_cancelled=False).values_list('receipt_number', flat=True))
        self.assertTrue(ivs)
        self.assertEqual({r['ref'] for r in detail['rows']} - ivs, set())
        txns =BankTransaction.objects.filter(sales_payment__in=rows)
        self.assertEqual(sorted((t.amount, t.source_type, t.reference) for t in txns),
                         [(self.D('-10.56'), 'DC_REBATE', self.so.so_number)] * 2)
        # ย้ายเดือน: แถวเดิม (ไม่สร้างซ้ำ) สมุดบัญชีตามไป
        self.client.post(self.url, {**data, 'month': '2026-12-01'})
        self.assertEqual(rows.all().count(), 2)
        self.assertEqual({t.txn_date.month for t in BankTransaction.objects.filter(sales_payment__in=rows)}, {12})
        self.assertEqual(BankTransaction.objects.filter(source_type='DC_REBATE').count(), 2)

    def test_confirm_dc_with_adjustment(self):
        from .models import BankTransaction, DeductionAdjustment, SalesDeliveryLog
        SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs]).update(dc_amount=self.D('10'))
        month = datetime.date(2026, 12, 1)
        data = {'action': 'confirm_dc_only', 'apply': '1', 'month': month.isoformat(),
                '_selected_action': [l.pk for l in self.logs]}
        resp = self.client.post(self.url, {**data, 'adjustment': '-1.50'}, follow=True)
        self.assertContains(resp, 'ปรับยอด DC -1.50')
        adj = DeductionAdjustment.objects.get()
        self.assertEqual((adj.month, adj.kind, adj.amount), (month, 'DC', self.D('-1.50')))
        # ไม่ได้จ่ายผ่านแฟคตอริ่ง -> แถวแยก (หักน้อยลง 1.50 = เงินเข้า)
        self.assertEqual(BankTransaction.objects.get(deduction_adjustment=adj).amount, self.D('1.50'))
        # ว่าง = ไม่เปลี่ยน, กรอกใหม่ = แทน, 0 = ลบ
        self.client.post(self.url, data)
        self.assertEqual(DeductionAdjustment.objects.get().amount, self.D('-1.50'))
        self.client.post(self.url, {**data, 'adjustment': '2'})
        self.assertEqual(DeductionAdjustment.objects.get().amount, self.D('2'))
        self.client.post(self.url, {**data, 'adjustment': '0'})
        self.assertFalse(DeductionAdjustment.objects.exists())
        self.assertFalse(BankTransaction.objects.filter(deduction_adjustment__isnull=False).exists())
        for bad in ('abc', '1.234'):
            self.assertEqual(self.client.post(self.url, {**data, 'adjustment': bad}).status_code, 200, bad)
        self.assertFalse(DeductionAdjustment.objects.exists())

    def test_adjustment_needs_single_customer(self):
        from django.utils import timezone
        from .models import DeductionAdjustment, Product, SalesDeliveryLog
        other = Customer.objects.create(company_name='C2', contact_person='P', address='A', phone='0')
        so2 = SalesOrder.objects.create(customer=other, order_date=datetime.date(2026, 9, 1), vat_percent=self.D('7'))
        log2 = SalesDeliveryLog.objects.create(sales_order=so2, product=Product.objects.create(name='Z', sale_price=0),
                                               quantity_shipped=1,
                                               shipped_date=timezone.make_aware(datetime.datetime(2026, 9, 21, 10)))
        resp = self.client.post(self.url, {'action': 'confirm_dc_only', 'apply': '1', 'month': '2026-12-01',
                                           'adjustment': '-1', '_selected_action': [self.logs[0].pk, log2.pk]})
        self.assertContains(resp, 'ลูกค้าเดียวกันทั้งหมด')
        self.assertFalse(DeductionAdjustment.objects.exists())

    def test_bigc_paid_migration_marks_status_only(self):
        import importlib
        from unittest import mock
        from django.apps import apps as django_apps
        from .models import SalesDeliveryLog, SalesPayment, receipt_payment_states
        mig = importlib.import_module('stocks.migrations.0131_bigc_paid_before_202610')
        fake = [(self.receipt.receipt_number, 2, '0')]
        with mock.patch.object(importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031'),
                               'IVS', fake):
            mig.mark_paid(django_apps, None)
        self.assertTrue(all(SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs])
                            .values_list('is_revenue_confirmed', flat=True)))
        self.assertEqual(receipt_payment_states([self.so.pk])[self.receipt.pk][0], 'PAID')
        self.assertFalse(SalesPayment.objects.exists())  # ไม่สร้างรายการรับเงิน
        # แก้แถวในหน้า A5 (เช่นติ๊ก DC) -> ไม่สร้างยอดรับเงินเต็มจำนวนขึ้นมาเอง
        log = self.logs[0]
        from .admin import ShipmentAccountingAdmin
        from .models import ShipmentAccounting
        from django.contrib import admin as dj_admin
        ma = ShipmentAccountingAdmin(ShipmentAccounting, dj_admin.site)
        form = mock.Mock(changed_data=['is_dc_confirmed'])
        obj = ShipmentAccounting.objects.get(pk=log.pk)
        obj.is_dc_confirmed = True
        ma.save_model(mock.Mock(), obj, form, True)
        self.assertFalse(SalesPayment.objects.filter(deduction_kind='').exists())

    def test_bigc_undo_dc_deduct_nov(self):
        import importlib
        from unittest import mock
        from django.apps import apps as django_apps
        from .models import (BankAccount, BankTransaction, DeductionAdjustment, SalesDeliveryLog, SalesPayment)
        BankAccount.objects.filter(pk=self.bank.pk).update(is_default=True)
        SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs]).update(dc_amount=self.D('10'))
        self.client.post(self.url, {'action': 'confirm_dc_only', 'apply': '1', 'month': '2026-11-01',
                                    'adjustment': '-3', '_selected_action': [l.pk for l in self.logs]})
        self.assertEqual(SalesPayment.objects.filter(deduction_kind='DC').count(), 2)
        self.assertEqual(BankTransaction.objects.count(), 3)  # 2 แถวหัก + ยอดปรับ
        mig = importlib.import_module('stocks.migrations.0132_bigc_undo_dc_deduct_202611')
        with mock.patch.object(importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031'),
                               'IVS', [(self.receipt.receipt_number, 2, '0')]):
            mig.undo(django_apps, None)
        self.assertFalse(SalesPayment.objects.filter(deduction_kind='DC').exists())
        self.assertFalse(DeductionAdjustment.objects.exists())
        self.assertFalse(BankTransaction.objects.exists())
        self.assertTrue(all(SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in self.logs])
                            .values_list('is_dc_confirmed', flat=True)))

    def test_bigc_dc_green_before_sep(self):
        import importlib
        from unittest import mock
        from django.apps import apps as django_apps
        from django.utils import timezone
        from .models import SalesDeliveryLog, SalesPayment
        aug = SalesDeliveryLog.objects.filter(pk=self.logs[0].pk)
        aug.update(shipped_date=timezone.make_aware(datetime.datetime(2026, 8, 31, 23, 0)))
        mig = importlib.import_module('stocks.migrations.0133_bigc_dc_green_before_202609')
        with mock.patch.object(importlib.import_module('stocks.migrations.0128_bigc_rebate_confirm_to_20261031'),
                               'IVS', [(self.receipt.receipt_number, 2, '0')]):
            mig.mark_dc(django_apps, None)
        self.assertTrue(aug.get().is_dc_confirmed)  # 31/08 23:00 เวลาไทย = ก่อน 01/09
        self.assertFalse(SalesDeliveryLog.objects.get(pk=self.logs[1].pk).is_dc_confirmed)  # 21/09 ไม่แตะ
        self.assertFalse(SalesPayment.objects.exists())

    def test_confirm_page_lists_iv_once(self):
        resp = self.client.post(self.url, {'action': 'receive_payment',
                                           '_selected_action': [l.pk for l in self.logs]})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'name="amount_{self.receipt.pk}"', count=1)
        self.assertContains(resp, 'value="receive_payment"')

    def test_apply_creates_payment_linked_to_iv(self):
        from .models import SalesPayment, SalesDeliveryLog
        resp = self.client.post(self.url, {
            'action': 'receive_payment', '_selected_action': [l.pk for l in self.logs], 'apply': '1',
            'bank_account': self.bank.pk, 'payment_date': '2026-10-09', f'amount_{self.receipt.pk}': '600'})
        self.assertEqual(resp.status_code, 302)
        pays = SalesPayment.objects.filter(order=self.so, deduction_kind='')
        self.assertEqual([(p.receipt_id, p.amount) for p in pays], [(self.receipt.pk, self.D('600'))])
        # ไม่ติ๊ก flag เดิม (จะล็อคตารางรับเงินของ S2 และสร้างยอดเต็มซ้ำ)
        self.assertFalse(SalesDeliveryLog.objects.filter(is_revenue_confirmed=True).exists())


class SalesRebatePerIvPaidTests(TestCase):
    """A7 สัญญาขาย: รับเงินครบดูราย IV — SO เดียวมีหลาย IV (ลูกค้าห้าง) IV เก่าที่จ่ายแล้วต้องเข้าเงื่อนไข"""

    def test_paid_iv_eligible_even_if_so_partially_paid(self):
        from decimal import Decimal
        from django.utils import timezone
        from .models import (Product, SalesContract, ContractCondition, SalesDeliveryLog,
                             sales_rebate_candidates)
        customer = Customer.objects.create(company_name='BigC', contact_person='P', address='A', phone='0')
        so = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 9, 1),
                                       vat_percent=Decimal('7'))
        product = Product.objects.create(name='Bag', sale_price=0)
        mk = lambda d: SalesDeliveryLog.objects.create(
            sales_order=so, product=product, quantity_shipped=1,
            shipped_date=timezone.make_aware(datetime.datetime(2026, 9, d, 10)))
        old, new = mk(10), mk(20)
        SalesReceipt.objects.filter(sales_order=so).update(grand_total=Decimal('1000'))
        SalesDeliveryLog.objects.filter(pk=old.pk).update(is_revenue_confirmed=True)  # IV เก่า = Paid
        self.assertNotIn(SalesOrder.objects.get(pk=so.pk).payment_status, ('Paid', 'SETTLED'))
        contract = SalesContract.objects.create(customer=customer, contract_name='K',
                                                start_date=datetime.date(2026, 9, 1),
                                                end_date=datetime.date(2026, 12, 31))
        ContractCondition.objects.create(contract=contract, value=Decimal('5'))
        paid = [l['delivery'].pk for r in sales_rebate_candidates(contract) for l in r['lines']]
        unpaid = [l['delivery'].pk for r in sales_rebate_candidates(contract, False) for l in r['lines']]
        self.assertEqual((paid, unpaid), ([old.pk], [new.pk]))

    def test_confirm_many_ivs_two_conditions_one_payout(self):
        from decimal import Decimal
        from django.utils import timezone
        from .models import (Product, SalesContract, ContractCondition, SalesDeliveryLog, RebatePayout,
                             create_sales_rebate_payouts, sales_rebate_candidates)
        customer = Customer.objects.create(company_name='BigC', contact_person='P', address='A', phone='0')
        so = SalesOrder.objects.create(customer=customer, order_date=datetime.date(2026, 9, 1), vat_percent=Decimal('7'))
        a, b = Product.objects.create(name='A', sale_price=0), Product.objects.create(name='B', sale_price=0)
        mk = lambda p, d: SalesDeliveryLog.objects.create(
            sales_order=so, product=p, quantity_shipped=1, shipped_date=timezone.make_aware(datetime.datetime(2026, 9, d, 10)))
        logs = [mk(a, 5), mk(b, 5), mk(a, 12), mk(a, 20)]
        SalesReceipt.objects.filter(sales_order=so).update(grand_total=Decimal('1000'))
        SalesDeliveryLog.objects.filter(pk__in=[l.pk for l in logs]).update(is_revenue_confirmed=True, shipment_value=Decimal('100'))
        contract = SalesContract.objects.create(customer=customer, contract_name='K', start_date=datetime.date(2026, 9, 1),
                                                end_date=datetime.date(2026, 12, 31))
        ca = ContractCondition.objects.create(contract=contract, type='PRODUCT_BASED', product=a, value=Decimal('5'))
        cb = ContractCondition.objects.create(contract=contract, type='PRODUCT_BASED', product=b, value=Decimal('10'))
        rows = sales_rebate_candidates(contract)
        picks = {(r['cond'].pk, r['receipt_id']) for r in rows if r['shipped_date'].day != 20}  # ไม่ติ๊ก IV 20/09
        self.assertEqual(create_sales_rebate_payouts(contract, picks)[0], 1)
        payout = RebatePayout.objects.get()  # กดครั้งเดียว = A6 ใบเดียว (2 IV, 2 เงื่อนไข)
        self.assertEqual((payout.items.count(), payout.total_sales_amount, payout.rebate_amount),
                         (3, Decimal('300'), Decimal('20')))
        self.assertEqual(set(payout.items.values_list('condition_id', flat=True)), {ca.pk, cb.pk})
        left = [l['delivery'].pk for r in sales_rebate_candidates(contract) for l in r['lines']]
        self.assertEqual(left, [logs[3].pk])  # IV ที่ไม่ติ๊กยังค้าง, ที่ติ๊กไม่นับซ้ำ
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        resp = self.client.get(f'/admin/stocks/rebatepayout/{payout.pk}/detail/')
        self.assertContains(resp, '20.00')
        self.assertContains(resp, '10.00%')
        from .models import contract_unpaid_summary
        self.assertEqual(contract_unpaid_summary(contract)['pending'], {'THB': Decimal('20')})  # A7: รอจ่าย 20
        payout.delete()  # ลบใน A6 -> IV กลับมาให้เลือกใน A7 เหมือนยังไม่เคยกด
        back = sorted(l['delivery'].pk for r in sales_rebate_candidates(contract) for l in r['lines'])
        self.assertEqual(back, sorted(l.pk for l in logs))
        self.assertEqual(contract_unpaid_summary(contract)['pending'], {})


class RebatePayoutDeductTests(TestCase):
    """A6 สัญญาขาย: หักจากเงินลูกค้า (แทนจ่ายแยก) — 1 รายการ Sale Contract ต่อใบ ไม่รวมกับก้อน DC/Rebate ของ A5"""

    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth.models import User
        from .models import BankAccount, SalesContract
        self.D = Decimal
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.bank = BankAccount.objects.create(name='B', is_default=True, opening_date=datetime.date(2026, 1, 1))
        self.customer = Customer.objects.create(company_name='C', contact_person='P', address='A', phone='0')
        so = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 9, 1))
        self.so = SalesOrder.objects.get(pk=so.pk)
        self.receipt = SalesReceipt.objects.create(sales_order=self.so, shipped_date=datetime.date(2026, 9, 21),
                                                   due_date=datetime.date(2026, 11, 2))
        SalesReceipt.objects.filter(pk=self.receipt.pk).update(grand_total=Decimal('1000'))
        self.contracts = [SalesContract.objects.create(customer=self.customer, contract_name=n,
                                                       start_date=datetime.date(2026, 1, 1),
                                                       end_date=datetime.date(2026, 12, 31)) for n in ('K1', 'K2')]
        self.payouts = [self.payout(c, amt) for c, amt in zip(self.contracts, ('50', '30'))]

    def payout(self, contract, amount):
        from .models import RebatePayout
        return RebatePayout.objects.create(contract=contract, period_start=datetime.date(2026, 9, 1),
                                           period_end=datetime.date(2026, 9, 30),
                                           payout_date=datetime.date(2026, 11, 5),
                                           total_sales_amount=1000, rebate_amount=self.D(amount))

    def sell_factoring(self):
        from .models import BankAccount
        fx = BankAccount.objects.create(name='FX', account_type='FACTORING', linked_account=self.bank,
                                        advance_percent=80, factoring_interest_rate=0)
        Customer.objects.filter(pk=self.customer.pk).update(receiving_account=fx)
        self.client.post('/admin/stocks/salesreceipt/', {
            'action': 'sell_factoring_by_receipt', '_selected_action': [self.receipt.pk], 'apply': '1',
            'advance_date': '2026-10-16'})
        return fx

    def deduct(self, month='2026-11-01', payouts=None, amounts=None):
        data = {'action': 'deduct_from_customer', 'apply': '1', 'month': month,
                '_selected_action': [p.pk for p in (payouts or self.payouts)]}
        data.update({f'amount_{pk}': v for pk, v in (amounts or {}).items()})
        return self.client.post('/admin/stocks/rebatepayout/', data)

    def pay(self, payouts, amounts=None):
        data = {'action': 'pay_separately', 'apply': '1', 'bank_account': self.bank.pk,
                'payment_date': '2026-12-05', '_selected_action': [p.pk for p in payouts]}
        data.update({f'amount_{pk}': v for pk, v in (amounts or {}).items()})
        return self.client.post('/admin/stocks/rebatepayout/', data)

    def status(self, payout):
        from .models import RebatePayout
        return RebatePayout.objects.get(pk=payout.pk).status

    def transfer_total(self):
        from django.db.models import Sum
        from .models import BankTransaction
        return BankTransaction.objects.filter(bank_account=self.bank, source_type='FACTORING').aggregate(
            t=Sum('amount'))['t'] or 0

    def test_factoring_one_row_per_contract_and_net_reduced(self):
        from .models import BankTransaction
        fx = self.sell_factoring()
        before = self.transfer_total()
        self.assertEqual(self.deduct().status_code, 302)
        rows = BankTransaction.objects.filter(rebate_installment__payout__in=self.payouts).order_by('amount')
        self.assertEqual([(r.bank_account_id, r.amount) for r in rows], [(fx.pk, self.D('-50')), (fx.pk, self.D('-30'))])
        self.assertTrue(all('Sale Contract' in r.description for r in rows))
        self.assertIn('K1', rows[0].description)
        self.assertFalse(BankTransaction.objects.filter(reference='หัก DC/Rebate/ลดหนี้').exists())  # ไม่รวมก้อน
        self.assertEqual(before - self.transfer_total(), self.D('80'))
        self.assertEqual([self.status(p) for p in self.payouts], ['PAID', 'PAID'])

    def test_partial_deduct_then_pay_rest_separately(self):
        from .models import BankTransaction
        fx = self.sell_factoring()
        before = self.transfer_total()
        k1 = self.payouts[0]
        self.deduct(payouts=[k1], amounts={k1.pk: '20'})
        self.assertEqual(self.status(k1), 'PARTIAL')
        self.assertEqual(before - self.transfer_total(), self.D('20'))
        row = BankTransaction.objects.get(rebate_installment__payout=k1)
        self.assertEqual((row.bank_account_id, row.amount), (fx.pk, self.D('-20')))
        self.assertIn('งวด', row.description)
        # งวดที่ 2 จ่ายแยก ยอดคงค้าง (ค่าเริ่มต้น) = 30
        self.assertEqual(self.pay([k1]).status_code, 302)
        self.assertEqual(self.status(k1), 'PAID')
        rows = BankTransaction.objects.filter(rebate_installment__payout=k1).order_by('txn_date')
        self.assertEqual([(r.bank_account_id, r.amount) for r in rows],
                         [(fx.pk, self.D('-20')), (self.bank.pk, self.D('-30'))])
        self.assertEqual(before - self.transfer_total(), self.D('20'))  # จ่ายแยกไม่หักจากแฟคตอริ่ง

    def test_over_outstanding_rejected(self):
        from .models import RebatePayoutPayment
        k1 = self.payouts[0]
        self.deduct(payouts=[k1], amounts={k1.pk: '20'})
        resp = self.pay([k1], amounts={k1.pk: '30.01'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'ยอดไม่ถูกต้อง')
        self.assertEqual(RebatePayoutPayment.objects.filter(payout=k1).count(), 1)

    def test_without_factoring_goes_to_main_account(self):
        from .models import BankTransaction
        self.deduct(payouts=self.payouts[:1])
        row = BankTransaction.objects.get(rebate_installment__payout=self.payouts[0])
        self.assertEqual((row.bank_account_id, row.amount), (self.bank.pk, self.D('-50')))
        self.assertEqual(row.txn_date.month, 11)

    def test_delete_installment_restores_net_and_status(self):
        from .models import BankTransaction, RebatePayoutPayment
        self.sell_factoring()
        before = self.transfer_total()
        self.deduct()
        RebatePayoutPayment.objects.get(payout=self.payouts[0]).delete()
        self.assertEqual(self.status(self.payouts[0]), 'PENDING')
        self.assertFalse(BankTransaction.objects.filter(rebate_installment__payout=self.payouts[0]).exists())
        self.assertEqual(before - self.transfer_total(), self.D('30'))
        self.payouts[1].delete()
        self.assertEqual(self.transfer_total(), before)

    def test_move_installment_to_separate_moves_ledger(self):
        from .models import BankTransaction, RebatePayoutPayment
        self.sell_factoring()
        before = self.transfer_total()
        self.deduct(payouts=self.payouts[:1])
        inst = RebatePayoutPayment.objects.get(payout=self.payouts[0])
        inst.method = 'SEPARATE'
        inst.save()
        self.assertEqual(self.transfer_total(), before)
        row = BankTransaction.objects.get(rebate_installment=inst)
        self.assertEqual((row.bank_account_id, row.amount), (self.bank.pk, self.D('-50')))

    def test_paid_payout_skipped(self):
        self.pay(self.payouts[:1])
        self.deduct()
        self.assertEqual(self.payouts[0].installments.count(), 1)
        self.assertEqual(self.payouts[1].installments.get().method, 'DEDUCT')

    def test_change_page_inline_and_total_check(self):
        url = f'/admin/stocks/rebatepayout/{self.payouts[0].pk}/change/'
        resp = self.client.get(url)
        self.assertContains(resp, 'installments-0-amount')
        self.assertContains(resp, 'value="50.00"')
        # 2 งวดรวมเกินยอดใบ (50) -> ไม่บันทึก
        data = {'ref_invoice': '', 'payout_date': '2026-11-05', 'installments-TOTAL_FORMS': '2', 'installments-INITIAL_FORMS': '0',
                'installments-MIN_NUM_FORMS': '0', 'installments-MAX_NUM_FORMS': '1000',
                'items-TOTAL_FORMS': '0', 'items-INITIAL_FORMS': '0',
                'items-MIN_NUM_FORMS': '0', 'items-MAX_NUM_FORMS': '1000'}
        for i, amt in enumerate(('30', '30')):
            data.update({f'installments-{i}-method': 'SEPARATE', f'installments-{i}-amount': amt,
                         f'installments-{i}-paid_date': '2026-12-01', f'installments-{i}-bank_account': self.bank.pk})
        resp = self.client.post(url, data)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'เกินยอดของใบ')
        data['installments-1-amount'] = '20'
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.status(self.payouts[0]), 'PAID')
        self.assertContains(self.client.get('/admin/stocks/rebatepayout/'), 'จ่ายแล้ว')


    # ---- A6 รายการที่สร้างเอง (ไม่ได้มาจากสัญญา A7) ----
    def manual(self, amount='12.3456', **extra):
        from .models import PayoutCategory
        data = {'title': 'ค่าวางสินค้าใหม่', 'customer': self.customer.pk,
                'category': PayoutCategory.objects.get_or_create(name='สินค้าใหม่')[0].pk,
                'payout_date': '2026-11-10', 'rebate_amount': amount, 'ref_invoice': ''}
        data.update(extra)
        return self.client.post('/admin/stocks/rebatepayout/add/', data)

    def test_manual_create_and_bad_inputs(self):
        from .models import RebatePayout
        self.assertEqual(self.client.get('/admin/stocks/rebatepayout/add/').status_code, 200)
        for bad in ('abc', '1.23456', '-5', '0', '99999999999999999999', ''):
            resp = self.manual(bad)
            self.assertEqual(resp.status_code, 200, bad)
        self.assertEqual(self.manual(title='').status_code, 200)
        self.assertEqual(self.manual(customer='').status_code, 200)
        self.assertFalse(RebatePayout.objects.filter(contract__isnull=True).exists())
        self.assertEqual(self.manual().status_code, 302)
        p = RebatePayout.objects.get(contract__isnull=True)
        self.assertEqual((p.title, p.rebate_amount, p.status, p.period_start), (
            'ค่าวางสินค้าใหม่', self.D('12.3456'), 'PENDING', datetime.date(2026, 11, 10)))
        self.assertEqual(self.client.get(f'/admin/stocks/rebatepayout/{p.pk}/change/').status_code, 200)
        resp = self.client.get('/admin/stocks/rebatepayout/')
        self.assertContains(resp, 'ค่าวางสินค้าใหม่')
        self.assertContains(resp, 'รอจ่าย')

    def test_manual_pay_general_with_time(self):
        from .models import BankTransaction, RebatePayout
        self.manual('100.5')
        p = RebatePayout.objects.get(contract__isnull=True)
        resp = self.pay([p], amounts={})
        self.assertEqual(resp.status_code, 302)
        data = {'action': 'pay_separately', 'apply': '1', 'bank_account': self.bank.pk,
                'payment_date': '2026-12-05', 'payment_time': '14:30', '_selected_action': [p.pk]}
        p2 = RebatePayout.objects.create(title='X', customer=self.customer, payout_date=datetime.date(2026, 12, 1),
                                         period_start=datetime.date(2026, 12, 1), period_end=datetime.date(2026, 12, 1),
                                         rebate_amount=self.D('7'))
        data['_selected_action'] = [p2.pk]
        self.assertEqual(self.client.post('/admin/stocks/rebatepayout/', data).status_code, 302)
        row = BankTransaction.objects.get(rebate_installment__payout=p2)
        self.assertEqual((row.bank_account_id, row.amount, row.txn_date), (self.bank.pk, self.D('-7'), datetime.date(2026, 12, 5)))
        self.assertIn('เวลา 14:30', row.description)
        self.assertEqual(self.status(p), 'PAID')  # ไม่หายจากหน้ารายการ แสดงสถานะ + วิธี
        resp = self.client.get('/admin/stocks/rebatepayout/')
        self.assertContains(resp, 'จ่ายแล้ว')
        self.assertContains(resp, 'ทั่วไป')

    def test_pay_general_many_one_ledger_row_with_detail(self):
        from .models import BankTransaction, RebatePayoutPayment
        k1, k2 = self.payouts
        self.assertContains(self.client.post('/admin/stocks/rebatepayout/', {
            'action': 'pay_separately', '_selected_action': [k1.pk, k2.pk]}), 'value="50.00"')  # ค่าแรก = คงค้าง
        self.assertEqual(self.pay(self.payouts, amounts={k1.pk: '45.5', k2.pk: '30'}).status_code, 302)
        rows = BankTransaction.objects.filter(bank_account=self.bank, source_type='REBATE_PAYOUT')
        self.assertEqual(rows.count(), 1)  # ยอดเดียวในรายการเดินบัญชี
        txn = rows.get()
        self.assertEqual(txn.amount, self.D('-75.5'))
        self.assertTrue(txn.has_detail)
        resp = self.client.get(f'/admin/stocks/banktransaction/{txn.pk}/detail/')
        self.assertContains(resp, 'K1')
        self.assertContains(resp, 'K2')
        self.assertEqual((self.status(k1), self.status(k2)), ('PARTIAL', 'PAID'))
        RebatePayoutPayment.objects.get(payout=k2).delete()
        self.assertEqual(BankTransaction.objects.get(pk=txn.pk).amount, self.D('-45.5'))
        RebatePayoutPayment.objects.get(payout=k1).delete()
        self.assertFalse(BankTransaction.objects.filter(source_type='REBATE_PAYOUT').exists())

    def test_manual_deduct_appended_to_factoring_detail(self):
        from .models import BankTransaction, RebatePayout, factoring_settlement
        fx = self.sell_factoring()
        before = self.transfer_total()
        self.manual('25')
        p = RebatePayout.objects.get(contract__isnull=True)
        self.assertEqual(self.deduct(payouts=[p]).status_code, 302)
        self.assertEqual(self.status(p), 'PAID')
        self.assertEqual(before - self.transfer_total(), self.D('25'))
        row = BankTransaction.objects.get(rebate_installment__payout=p)
        self.assertEqual((row.bank_account_id, row.amount), (fx.pk, self.D('-25')))
        self.assertIn('ค่าวางสินค้าใหม่', row.description)
        self.assertIn('สินค้าใหม่', row.description)
        txn = BankTransaction.objects.filter(bank_account=self.bank, source_type='FACTORING').order_by('-txn_date').first()
        resp = self.client.get(f'/admin/stocks/banktransaction/{txn.pk}/detail/')
        self.assertContains(resp, 'ค่าวางสินค้าใหม่')
        sheet = factoring_settlement(fx, row.factoring_payment.payment_date)
        self.assertIn(self.D('25'), [d['amount'] for g in sheet['batches'] for d in g.get('deductions', [])])
        self.assertContains(self.client.get('/admin/stocks/rebatepayout/'), 'ตามกำหนดชำระ')


class ProductionPlanStartedTests(TestCase):
    """O5: toggle เริ่มผลิต + ช่องผลิตได้ <-> แถวรับของผลิตเสร็จ (ProductionLog) ในใบ PD"""

    def setUp(self):
        import json
        from decimal import Decimal
        from django.contrib.auth.models import User
        from django.utils import timezone
        from .models import (BOM, BOMIngredient, Machine, MachineProductCapacity, Product, ProductBarcode,
                             ProductionOrder, ProductionPlanSlot)
        self.json = json
        self.user = User.objects.create_superuser('boss', 'b@example.test', 'x')
        self.client.force_login(self.user)
        self.material = Product.objects.create(name='เม็ดพลาสติก', stock_quantity=1000)
        self.product = Product.objects.create(name='แก้ว', has_bom=True)
        bc = ProductBarcode.objects.create(product=self.product, code='885')
        bom = BOM.objects.create(name='885', product=self.product)
        BOMIngredient.objects.create(bom=bom, material=self.material, quantity=Decimal('0.1'))
        self.machine = Machine.objects.create(name='ฉีด 1', machine_type='ฉีด')
        self.machine2 = Machine.objects.create(name='ฉีด 2', machine_type='ฉีด')
        for m in (self.machine, self.machine2):
            MachineProductCapacity.objects.create(machine=m, product=self.product, barcode_obj=bc, output_qty=1000, hours=1)
        self.order = ProductionOrder(product=self.product, barcode_obj=bc, quantity_planned=5000)
        self.order.save()
        self.today = timezone.localdate()
        self.slot = ProductionPlanSlot.objects.create(order=self.order, machine=self.machine, plan_date=self.today, quantity=1000)
        self.slot2 = ProductionPlanSlot.objects.create(order=self.order, machine=self.machine2, plan_date=self.today, quantity=1000)

    def act(self, **payload):
        payload.setdefault('date', self.today.isoformat())
        return self.client.post('/production-plan/action/', self.json.dumps(payload), content_type='application/json')

    def card(self, resp, slot):
        for m in resp.json()['board']['machines']:
            for s in m['slots']:
                if s['id'] == slot.pk:
                    return s

    def reload(self):
        for o in (self.order, self.product, self.material, self.slot):
            o.refresh_from_db()

    def test_toggle_start_changes_status_and_labels(self):
        r = self.act(op='start', slot_id=self.slot.pk, started=True)
        self.assertEqual(r.status_code, 200)
        self.reload()
        self.assertEqual(self.order.status, 'Started')
        self.assertEqual(self.card(r, self.slot)['status'], 'เริ่มผลิต')
        self.assertEqual(self.card(r, self.slot2)['status'], 'ระหว่างผลิต')
        r = self.act(op='start', slot_id=self.slot.pk, started=False)
        self.reload()
        self.assertEqual(self.order.status, 'Draft')
        self.assertEqual(self.card(r, self.slot2)['status'], 'ร่าง')

    def test_produced_creates_edits_and_removes_log_with_stock(self):
        from .models import ProductionLog
        self.act(op='start', slot_id=self.slot.pk, started=True)
        r = self.act(op='produced', slot_id=self.slot.pk, qty='800')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.card(r, self.slot)['produced'], 800)
        log = ProductionLog.objects.get(plan_slot=self.slot)
        self.reload()
        self.assertEqual((log.quantity_finished, self.order.quantity_actual, self.product.stock_quantity), (800, 800, 800))
        self.assertEqual(self.material.stock_quantity, 1000 - 80)
        # แก้ใน O5 -> แถวเดิม ปรับสต็อกเฉพาะส่วนต่าง
        self.act(op='produced', slot_id=self.slot.pk, qty='1,000')
        self.reload()
        self.assertEqual(ProductionLog.objects.count(), 1)
        self.assertEqual((self.order.quantity_actual, self.product.stock_quantity, self.material.stock_quantity), (1000, 1000, 900))
        # เอาติ๊กออก -> ลบแถวรับ คืนสต็อก แต่ยังมีอีกการ์ด? ไม่มี -> ร่าง
        self.act(op='start', slot_id=self.slot.pk, started=False)
        self.reload()
        self.assertFalse(ProductionLog.objects.exists())
        self.assertEqual((self.order.quantity_actual, self.product.stock_quantity, self.order.status), (0, 0, 'Draft'))
        self.assertEqual(self.material.stock_quantity, 1000)

    def test_edit_log_in_pd_shows_in_o5_and_adjusts_stock(self):
        from .models import ProductionLog
        self.act(op='start', slot_id=self.slot.pk, started=True)
        self.act(op='produced', slot_id=self.slot.pk, qty='800')
        log = ProductionLog.objects.get(plan_slot=self.slot)
        log.quantity_finished = 500
        log.save()
        self.reload()
        self.assertEqual((self.order.quantity_actual, self.product.stock_quantity), (500, 500))
        r = self.client.get(f'/production-plan/data/?date={self.today.isoformat()}')
        card = [s for m in r.json()['machines'] for s in m['slots'] if s['id'] == self.slot.pk][0]
        self.assertEqual(card['produced'], 500)
        log.delete()
        r = self.client.get(f'/production-plan/data/?date={self.today.isoformat()}')
        card = [s for m in r.json()['machines'] for s in m['slots'] if s['id'] == self.slot.pk][0]
        self.assertEqual((card['produced'], card['started']), (0, True))

    def test_produced_updates_waiting_quantity(self):
        # 5000 - 1000 - 1000 = 3000 รอลงเครื่อง
        r = self.act(op='start', slot_id=self.slot.pk, started=True)
        self.assertEqual(self.card(r, self.slot)['unplanned'], 3000)
        r = self.act(op='produced', slot_id=self.slot.pk, qty='800')     # ขาด 200 กลับไปรอ
        self.assertEqual(self.card(r, self.slot)['unplanned'], 3200)
        self.assertEqual([o['unplanned'] for o in r.json()['board']['pool']], [3200])
        r = self.act(op='produced', slot_id=self.slot.pk, qty='1200')    # เกิน 200 หักรอลง
        self.assertEqual(self.card(r, self.slot)['unplanned'], 2800)
        r = self.act(op='start', slot_id=self.slot.pk, started=False)     # เอาติ๊กออก = นับตามแผนการ์ด
        self.assertEqual(self.card(r, self.slot)['unplanned'], 3000)

    def test_produced_drives_machine_hours(self):
        # 1000 ชิ้น / 1 ชม. ; การ์ด 1000 = 1 ชม.
        def machine(resp):
            return [m for m in resp.json()['board']['machines'] if m['id'] == self.machine.pk][0]
        r = self.act(op='start', slot_id=self.slot.pk, started=True)
        self.assertEqual((self.card(r, self.slot)['hours'], machine(r)['used']), (1.0, 1.0))   # ยังไม่กรอก = ตามแผน
        r = self.act(op='produced', slot_id=self.slot.pk, qty='800')
        self.assertEqual((self.card(r, self.slot)['hours'], machine(r)['used']), (0.8, 0.8))
        # ใบเดิมลงซ้ำการ์ดที่กรอกผลิตได้แล้วไม่ได้ (ยอดที่เพิ่มจะไม่ถูกนับ)
        self.assertEqual(self.act(op='place', order_id=self.order.pk, machine_id=self.machine.pk).status_code, 400)
        # เวลาเต็ม 1 ชม. -> เหลือว่าง 0.2 ชม. ใบอื่นลงได้ 200 ชิ้น
        from .models import ProductionOrder
        other = ProductionOrder(product=self.product, barcode_obj=self.order.barcode_obj, quantity_planned=1000)
        other.save()
        self.act(op='capacity', machine_id=self.machine.pk, hours='1')
        r = self.act(op='place', order_id=other.pk, machine_id=self.machine.pk)
        self.assertEqual(r.status_code, 200, r.json())
        self.assertEqual(machine(r)['used'], 1.0)
        self.assertIn('200', r.json()['message'])
        # แก้จำนวนการ์ดที่กรอกผลิตได้แล้ว ไม่กินเวลาเพิ่ม (เวลาคิดจากผลิตได้)
        r = self.act(op='qty', slot_id=self.slot.pk, qty='3000')
        self.assertEqual(r.status_code, 200, r.json())
        self.assertEqual(machine(r)['used'], 1.0)
        # พิมพ์ใบงาน: ยอดของการ์ดนี้ = ผลิตได้
        html = self.client.get(f'/production-plan/print/?machine={self.machine.pk}').content.decode()
        self.assertIn('ผลิตได้ 800 ชิ้น', html)

    def test_bad_inputs_never_500(self):
        self.act(op='start', slot_id=self.slot.pk, started=True)
        for bad in ('abc', '-1', '1.5', '', None, '9' * 30, {'x': 1}):
            r = self.act(op='produced', slot_id=self.slot.pk, qty=bad)
            self.assertEqual(r.status_code, 400, bad)
        r = self.act(op='produced', slot_id=self.slot2.pk, qty='10')   # ยังไม่ติ๊ก
        self.assertEqual(r.status_code, 400)
        r = self.act(op='start', slot_id='x', started=True)
        self.assertEqual(r.status_code, 400)

    def test_started_card_cannot_move_or_be_removed(self):
        self.act(op='start', slot_id=self.slot.pk, started=True)
        self.assertEqual(self.act(op='move', slot_id=self.slot.pk, machine_id=None).status_code, 400)
        self.assertEqual(self.act(op='move', slot_id=self.slot.pk, machine_id=self.machine2.pk).status_code, 400)
        self.assertEqual(self.act(op='qty', slot_id=self.slot.pk, qty='0').status_code, 400)
        self.assertEqual(self.act(op='move', slot_id=self.slot.pk, machine_id=self.machine.pk, position=1).status_code, 200)

    def test_past_day_needs_unlock(self):
        import datetime
        from .models import ProductionPlanSlot
        past = ProductionPlanSlot.objects.create(order=self.order, machine=self.machine,
                                                 plan_date=self.today - datetime.timedelta(days=1), quantity=100)
        self.assertEqual(self.act(op='start', slot_id=past.pk, started=True).status_code, 400)
        self.assertEqual(self.act(op='start', slot_id=past.pk, started=True, allow_past=True).status_code, 200)
