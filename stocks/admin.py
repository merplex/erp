import uuid
import json
import datetime # ✅ เพิ่มตัวนี้
from django.contrib import admin
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin as UnfoldModelAdmin, TabularInline as UnfoldTabularInline, StackedInline as UnfoldStackedInline
from .models import ProductTag
from .models import *
from .models import (
    Product, ProductTag, ProductCategory, Supplier, 
    ProductBarcode, ProductSupplier,
    PurchaseOrder, PurchaseItem, PurchaseReceiptLog, PurchasePaymentLog,
    SalesOrder, SalesItem, SalesDeliveryLog, SalesPayment,
    ProductionOrder, ProductionMaterialUsage, ProductionLog,
    BOM, BOMIngredient, DocumentLock, StockPlanning, 
    StockAdjustment, Customer, CustomerProductContract, FinanceReport, 
    IncomeReport, ShipmentAccounting, InternationalPurchaseTracking,
    SalesReport,  # 👈 เพิ่มตัวที่ทำพังเมื่อกี้เข้าไปแล้วครับ!
    PurchaseReport,
)
from .models import DocumentLock, round_money, _delivery_local_date, _as_date
from types import SimpleNamespace
# 1. เปลี่ยนชื่อที่ปรากฏบนหัวเอกสาร (Header สีน้ำเงิน)
admin.site.site_header = "Meebun ERP"

# 2. เปลี่ยนชื่อที่ปรากฏบน Browser Tab (Title)
admin.site.site_title = "Meebun ERP Admin"

# 3. เปลี่ยนชื่อหัวข้อหลักในหน้าแรก (Index Title)
admin.site.index_title = "ยินดีต้อนรับสู่ระบบจัดการข้อมูล"

# ตั้งค่า global สำหรับทุกหน้า
admin.ModelAdmin.list_per_page = 200
admin.ModelAdmin.show_full_result_count = False
from django.contrib import messages

from django.contrib.admin import helpers  # <--- helpers ต้องดึงมาจาก admin ครับ
from django.contrib.admin.widgets import AutocompleteSelect
from django.utils.html import format_html
from django.core.exceptions import ValidationError, PermissionDenied
from django.forms import TextInput
from django.db import models # เพิ่มเพื่อรองรับ formfield_overrides
from django.db import transaction
from django.db.models import Subquery, OuterRef, Q, Sum, F, DecimalField, ExpressionWrapper, Case, When, IntegerField, Value
from django.db.models.functions import TruncDate, Substr
from django.db.models import Max
from django.db.models.functions import Coalesce, Greatest
from django import forms # ✅ เพิ่มบรรทัดนี้ครับ ทำระบบ tag checkbox
from django.utils.safestring import mark_safe # ✅ ต้องมีบรรทัดนี้ครับ
# เพิ่มที่บรรทัดบนสุดของไฟล์ครับ
from django.http import HttpResponseRedirect
from django.http import HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.template.loader import render_to_string
from django.urls import reverse, path # ✅ 3บรรทัดนี้ สำหรับระบบล็อคเอกสาร
from django.contrib.contenttypes.models import ContentType
from django.contrib.admin.models import LogEntry
from django.core.paginator import Paginator
from datetime import timedelta
from django.utils import timezone
from decimal import Decimal, InvalidOperation
from unfold.contrib.filters.admin import RangeDateFilter as DjangoDateRangeFilter
from unfold.contrib.filters.admin import RangeDateTimeFilter as DjangoDateTimeRangeFilter
from unfold.contrib.filters.admin import (
    AutocompleteSelectMultipleFilter,
    MultipleChoicesDropdownFilter,
    BooleanRadioFilter,
    RadioFilter as UnfoldRadioFilter,
    CheckboxFilter,
)
from django.db.models import Exists
from django.core.validators import EMPTY_VALUES
from django.forms import ValidationError as FilterValidationError
from unfold.utils import parse_datetime_str
from unfold.decorators import action as unfold_action
from unfold.widgets import UnfoldAdminRadioSelectWidget, INPUT_CLASSES, SELECT_CLASSES

def cost_str(value):
    """ต้นทุน (ทศนิยม 4 ตำแหน่ง): แสดงอย่างน้อย 2 ตำแหน่ง ตัดศูนย์ท้ายเกินนั้น เช่น 12.50 / 12.3456 / 1,234.567"""
    text = f"{Decimal(value or 0):,.4f}"
    whole, frac = text.split('.')
    frac = frac.rstrip('0')
    return f"{whole}.{frac.ljust(2, '0')}"


# ช่องในหน้ายืนยันของ action (TemplateResponse เอง ไม่ผ่าน ModelAdmin) — ให้เป็นกล่องชัดๆ แบบช่องของ Unfold
def box_select(width):
    return forms.Select(attrs={'class': ' '.join(SELECT_CLASSES), 'style': f'max-width:{width}px;'})
BOX_DATE_ATTRS = {'type': 'date', 'class': ' '.join(INPUT_CLASSES), 'style': 'max-width:220px;'}
import re
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment


def _strip_html(text):
    if not isinstance(text, str):
        return '' if text is None else str(text)
    return re.sub(r'<[^>]+>', '', text).strip()


class RangeDateTimeFilter(DjangoDateTimeRangeFilter):
    """เหมือน unfold's RangeDateTimeFilter ทุกอย่าง ยกเว้นตอนกรอง:
    ถ้าเลือกวันที่แต่ไม่ได้กรอกเวลา ปกติ unfold จะไม่กรองฝั่งนั้นเลย (เงียบๆ ไม่มีผล)
    ที่นี่ถ้าไม่กรอกเวลา จะถือว่า "เริ่มต้นวัน" (00:01) / "สิ้นสุดวัน" (23:59) แทน
    ส่วนถ้าไม่เลือกวันที่เลย (ทั้งวันและเวลาว่าง) ยังคงไม่กรองฝั่งนั้นเหมือนเดิม
    (from ว่าง = ตั้งแต่รายการแรก, to ว่าง = ถึงรายการหลังสุด)"""

    def queryset(self, request, queryset):
        filters = {}

        date_value_from = self.used_parameters.get(f"{self.parameter_name}_from_0")
        time_value_from = self.used_parameters.get(f"{self.parameter_name}_from_1")
        if date_value_from not in EMPTY_VALUES and time_value_from in EMPTY_VALUES:
            time_value_from = "00:01"

        date_value_to = self.used_parameters.get(f"{self.parameter_name}_to_0")
        time_value_to = self.used_parameters.get(f"{self.parameter_name}_to_1")
        if date_value_to not in EMPTY_VALUES and time_value_to in EMPTY_VALUES:
            time_value_to = "23:59"

        if date_value_from not in EMPTY_VALUES and time_value_from not in EMPTY_VALUES:
            filters[f"{self.parameter_name}__gte"] = parse_datetime_str(f"{date_value_from} {time_value_from}")

        if date_value_to not in EMPTY_VALUES and time_value_to not in EMPTY_VALUES:
            filters[f"{self.parameter_name}__lte"] = parse_datetime_str(f"{date_value_to} {time_value_to}")

        try:
            return queryset.filter(**filters)
        except (ValueError, FilterValidationError):
            return None


_NUMBER_RE = re.compile(r'-?\d[\d,]*(?:\.\d+)?')


def _display_number(value):
    """ค่าที่แสดงในคอลัมน์ -> ตัวเลข (รองรับ HTML/฿/คอมมา, เอาตัวเลขแรกของเซลล์)"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    from django.utils.html import strip_tags
    match = _NUMBER_RE.search(strip_tags(str(value)))
    return Decimal(match.group().replace(',', '')) if match else None


class ColumnTotalsMixin:
    """กล่องสรุปยอด (js/admin_sum_selected.js): ไม่ได้ติ๊ก/ติ๊กทั้งหน้า = ยอดรวมทุกรายการตามตัวกรอง (ทุกหน้า)
    endpoint <changelist>/column-totals/?_col=<field>&<ตัวกรองเดิม> คำนวณจากค่าที่แสดงในคอลัมน์จริงทีละแถว
    - fast_column_totals(qs, fields): คืน {field: ยอด} ด้วย DB aggregate สำหรับหน้าที่แถวเยอะ
    - column_totals_auto_limit: เกินจำนวนนี้ (และคำนวณแบบเร็วไม่ครบ) ให้ผู้ใช้กดคำนวณเอง กัน server หนัก"""
    column_totals_auto_limit = 3000

    def get_urls(self):
        info = self.model._meta.app_label, self.model._meta.model_name
        return [path('column-totals/', self.admin_site.admin_view(self.column_totals_view),
                     name='%s_%s_column_totals' % info)] + super().get_urls()

    def fast_column_totals(self, queryset, fields):
        return {}

    def column_totals_view(self, request):
        from django.http import JsonResponse
        from django.contrib.admin.utils import lookup_field
        if not self.has_view_or_change_permission(request):
            return JsonResponse({'error': 'forbidden'}, status=403)
        fields = request.GET.getlist('_col')
        force = request.GET.get('_force') == '1'
        params = request.GET.copy()
        for key in ('_col', '_force'):
            params.pop(key, None)
        request.GET = params
        try:
            cl = self.get_changelist_instance(request)
        except Exception:
            return JsonResponse({'error': 'bad filter'}, status=400)
        display = [f for f in cl.list_display if isinstance(f, str)]
        fields = [f for f in fields if f in display]
        qs = cl.queryset
        count = cl.result_count
        totals = {f: v for f, v in self.fast_column_totals(qs, fields).items() if f in fields}
        slow = [f for f in fields if f not in totals]
        if slow and count > self.column_totals_auto_limit and not force:
            return JsonResponse({'count': count, 'too_many': True, 'totals': {}})
        if slow:
            sums = {f: Decimal(0) for f in slow}
            seen = set()  # ค้นหาที่ join ตารางอื่นอาจได้แถวซ้ำ
            for obj in qs.iterator(chunk_size=500) if not qs._prefetch_related_lookups else qs:
                if obj.pk in seen:
                    continue
                seen.add(obj.pk)
                for f in slow:
                    try:
                        value = lookup_field(f, obj, self)[2]
                    except Exception:
                        continue
                    number = _display_number(value)
                    if number is not None:
                        sums[f] += number
            totals.update(sums)
        # ค่าเป็น dict = ยอดแยกตามสกุลเงิน {ป้ายสกุล: ยอด} (เช่น A3 ใบสั่งซื้อหลายสกุล — ไม่บวกข้ามสกุล)
        return JsonResponse({'count': count, 'totals': {
            f: ({k: float(x or 0) for k, x in v.items()} if isinstance(v, dict) else float(v or 0))
            for f, v in totals.items()}})


class ExportToExcelMixin:
    """เพิ่ม action Export Excel ให้ ModelAdmin ใดก็ได้"""

    @admin.action(description="📊 Export เป็น Excel")
    def export_to_excel(self, request, queryset):
        wb = openpyxl.Workbook()
        ws = wb.active
        # Excel ไม่รับ / \\ ? * [ ] : ในชื่อแผ่นงาน (เช่น "A6. รายการสัญญาซื้อ/ขาย")
        ws.title = re.sub(r'[\\/?*\[\]:]', '-', str(self.model._meta.verbose_name_plural or 'Export'))[:31]

        header_font = Font(bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='2563EB', end_color='2563EB', fill_type='solid')
        header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.row_dimensions[1].height = 28

        # รวบรวม columns จาก list_display
        columns = []
        for field_name in (self.list_display or []):
            if field_name == 'action_checkbox':
                continue
            header = field_name.replace('_', ' ').title()
            # หา short_description จาก admin method ก่อน
            if hasattr(self, field_name):
                attr = getattr(self, field_name)
                if hasattr(attr, 'short_description'):
                    header = attr.short_description
            else:
                # ลองหาจาก model field
                try:
                    field = self.model._meta.get_field(field_name)
                    header = str(field.verbose_name).capitalize()
                except Exception:
                    # ลองหาจาก model method/property
                    if hasattr(self.model, field_name):
                        attr = getattr(self.model, field_name)
                        if hasattr(attr, 'short_description'):
                            header = attr.short_description
            columns.append((header, field_name))

        # เขียน header row
        for col_idx, (header, _) in enumerate(columns, start=1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align

        # keyword ที่บ่งบอกว่า field นี้ควรเป็น text (ไม่แปลงเป็นตัวเลข)
        TEXT_FIELD_KEYWORDS = ('code', 'barcode', 'บาร์โค้ด', 'รหัส', 'เลขที่', 'เบอร์', 'phone', 'tax')

        # เขียนข้อมูล
        for row_idx, obj in enumerate(queryset, start=2):
            for col_idx, (header, field_name) in enumerate(columns, start=1):
                value = ''
                is_text_field = any(k in field_name.lower() or k in header.lower()
                                    for k in TEXT_FIELD_KEYWORDS)
                try:
                    if hasattr(self, field_name):
                        raw = getattr(self, field_name)(obj)
                    elif hasattr(obj, field_name):
                        raw = getattr(obj, field_name)
                        if callable(raw):
                            raw = raw()
                    else:
                        raw = ''
                    value = _strip_html(str(raw)) if raw is not None else ''
                    if not is_text_field:
                        # แปลงตัวเลขถ้าทำได้
                        clean = value.replace(',', '').replace('%', '').strip()
                        if clean:
                            try:
                                value = int(clean) if '.' not in clean else float(clean)
                            except ValueError:
                                pass
                except Exception:
                    value = ''
                cell = ws.cell(row=row_idx, column=col_idx, value=value)
                # บังคับ format text สำหรับ barcode/code field
                if is_text_field and isinstance(value, str):
                    cell.number_format = '@'

        # ปรับความกว้าง column อัตโนมัติ
        for col in ws.columns:
            max_len = max((len(str(cell.value or '')) for cell in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)

        ws.freeze_panes = 'A2'

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        model_name = self.model._meta.model_name
        response['Content-Disposition'] = f'attachment; filename="{model_name}_export.xlsx"'
        wb.save(response)
        return response


class DocumentLockMixin:
    def change_view(self, request, object_id, form_url='', extra_context=None):
        content_type = ContentType.objects.get_for_model(self.model)
        
        # 1. เช็คว่ามีใครล็อกใบนี้อยู่ไหม
        lock = DocumentLock.objects.filter(content_type=content_type, object_id=object_id).first()
        
        if lock:
            # 2. ถ้ามีคนล็อกอยู่ และไม่ใช่เรา + ล็อกยังไม่หมดอายุ -> "ห้ามเข้า"
            if lock.user != request.user and not lock.is_expired():
                messages.error(
                    request, 
                    f"⛔ หยุดก่อน! ใบนี้กำลังถูกแก้ไขโดย {lock.user.get_full_name() or lock.user.username} "
                    f"กรุณารอประมาณ 10 นาที หรือติดต่อผู้ใช้คนดังกล่าวค่ะ"
                )
                # ดีดกลับไปหน้า List ทันที
                return HttpResponseRedirect(reverse(f'admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist'))
            
            # 3. ถ้าเป็นเราเอง หรือล็อกมันหมดอายุแล้ว -> "ต่ออายุล็อก"
            lock.user = request.user
            lock.save()
        else:
            # 4. ถ้ายังไม่มีใครล็อก -> "สร้างล็อกใหม่"
            DocumentLock.objects.create(content_type=content_type, object_id=object_id, user=request.user)
            
        return super().change_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        # เมื่อกด Save เสร็จสมบูรณ์ -> "ปลดล็อก" ให้คนอื่นเข้าต่อได้ทันที
        super().save_model(request, obj, form, change)
        content_type = ContentType.objects.get_for_model(self.model)
        DocumentLock.objects.filter(content_type=content_type, object_id=obj.pk).delete()

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        response = super().render_change_form(request, context, add, change, form_url, obj)
        if obj and change:
            content_type = ContentType.objects.get_for_model(self.model)
            script = (
                f'<script>'
                f'function _sendUnlockDoc(){{'
                f'var fd=new FormData();'
                f'fd.append("content_type_id","{content_type.pk}");'
                f'fd.append("object_id","{obj.pk}");'
                # แนบ CSRF token ไปด้วยเสมอ (ไม่พึ่ง @csrf_exempt อย่างเดียว เผื่อ middleware ไม่ยกเว้นให้จริง)
                f'var _m=document.cookie.match(/csrftoken=([^;]+)/);'
                f'var _csrf=_m?_m[1]:(document.querySelector("[name=csrfmiddlewaretoken]")||{{}}).value;'
                f'if(_csrf)fd.append("csrfmiddlewaretoken",_csrf);'
                f'navigator.sendBeacon("/admin/unlock-doc/",fd);'
                f'}}'
                # beforeunload ใช้ไม่ได้เสมอไป (มือถือ/LINE in-app browser/bfcache มักไม่ยิง)
                # เลยเสริม pagehide กับ visibilitychange ไว้ด้วยกันไม่ให้ lock ค้าง
                f'window.addEventListener("beforeunload",_sendUnlockDoc);'
                f'window.addEventListener("pagehide",_sendUnlockDoc);'
                f'document.addEventListener("visibilitychange",function(){{'
                f'if(document.visibilityState==="hidden")_sendUnlockDoc();'
                f'}});'
                f'</script>'
            )
            response.render()
            response.content = response.content.replace(b'</body>', script.encode() + b'</body>', 1)
        return response

class DetailedHistoryMixin:
    """
    ปกติ Django log ("ประวัติ"/History) จะบอกแค่ *ชื่อ field* ที่ถูกแก้ (เช่น
    "Changed latest_buy_price") ไม่บอกว่าแก้จากค่าอะไรเป็นค่าอะไร — mixin นี้
    เขียน change_message ใหม่ให้มีค่าเดิม → ค่าใหม่ครบ ทั้ง field บนฟอร์มหลัก
    และทุก inline (เช่น ราคา supplier ใน W1, บาร์โค้ด, ราคาสัญญาลูกค้า)
    """

    def _fmt_value(self, value):
        if value in (None, ''):
            return '(ว่าง)'
        if isinstance(value, bool):
            return 'ใช่' if value else 'ไม่ใช่'
        return str(value)

    def _field_diffs(self, form, field_names):
        lines = []
        for field_name in field_names:
            if field_name not in form.fields:
                continue
            old_val = form.initial.get(field_name)
            new_val = getattr(form.instance, field_name, None)
            # initial ของ FK field เก็บเป็น pk ดิบ ๆ แปลงเป็น object ก่อน เพื่อ str() อ่านง่าย
            field = form.fields[field_name]
            if hasattr(field, 'queryset') and old_val is not None and not hasattr(old_val, 'pk'):
                try:
                    old_val = field.queryset.model.objects.filter(pk=old_val).first() or old_val
                except Exception:
                    pass
            old_s, new_s = self._fmt_value(old_val), self._fmt_value(new_val)
            if old_s == new_s:
                continue
            label = field.label or field_name
            lines.append(f"{label}: {old_s} → {new_s}")
        return lines

    def construct_change_message(self, request, form, formsets, add=False):
        if add:
            return super().construct_change_message(request, form, formsets, add)

        messages = []
        if form.changed_data:
            diffs = self._field_diffs(form, form.changed_data)
            if diffs:
                messages.append("แก้ไข: " + "; ".join(diffs))

        for formset in (formsets or []):
            for obj in formset.new_objects:
                messages.append(f"เพิ่ม {obj._meta.verbose_name}: {obj}")

            if formset.changed_objects:
                form_by_pk = {f.instance.pk: f for f in formset.forms if f.instance.pk}
                for changed_object, changed_fields in formset.changed_objects:
                    matched_form = form_by_pk.get(changed_object.pk)
                    diffs = self._field_diffs(matched_form, changed_fields) if matched_form else []
                    detail = "; ".join(diffs) if diffs else ", ".join(changed_fields)
                    messages.append(f"แก้ไข {changed_object._meta.verbose_name} ({changed_object}): {detail}")

            for obj in formset.deleted_objects:
                messages.append(f"ลบ {obj._meta.verbose_name}: {obj}")

        if not messages:
            return super().construct_change_message(request, form, formsets, add)
        return "\n".join(messages)


class PurchaseOrderTagsFilter(AutocompleteSelectMultipleFilter):
    """
    Filter 'By tag ของสินค้าในใบ' สำหรับ PurchaseOrder/FinanceReport — ใช้ Exists()
    แทนการ .filter(items__product__tags__in=...) ตรงๆ เพราะ join แบบนั้นจะไปชน join
    เดิมที่ annotate(Sum('items__...')) ใช้อยู่แล้ว (ใน FinanceReportAdmin) ทำให้ยอดรวม
    เงินพองขึ้นถ้า item ตัวเดียวมีหลาย tag ตรงกับตัวกรองพร้อมกัน — Exists() ปลอดภัยกว่า
    เพราะเป็นแค่เงื่อนไข boolean ไม่เพิ่ม join ให้ query หลัก
    """
    def queryset(self, request, queryset):
        value = self.value()
        ids = value if isinstance(value, (list, tuple)) else ([value] if value else [])
        ids = [v for v in ids if v not in EMPTY_VALUES]
        if not ids:
            return queryset
        from django.db.models import Exists, OuterRef
        from .models import PurchaseItem
        sub = PurchaseItem.objects.filter(purchase_order=OuterRef('pk'), product__tags__id__in=ids)
        return queryset.filter(Exists(sub))


class SalesOrderTagsFilter(AutocompleteSelectMultipleFilter):
    """เหมือน PurchaseOrderTagsFilter แต่ฝั่งขาย (SalesOrder/IncomeReport)"""
    def queryset(self, request, queryset):
        value = self.value()
        ids = value if isinstance(value, (list, tuple)) else ([value] if value else [])
        ids = [v for v in ids if v not in EMPTY_VALUES]
        if not ids:
            return queryset
        from django.db.models import Exists, OuterRef
        from .models import SalesItem
        sub = SalesItem.objects.filter(sales_order=OuterRef('pk'), product__tags__id__in=ids)
        return queryset.filter(Exists(sub))


class ProductOnlyFilter(admin.SimpleListFilter):
    title = 'ประเภทรายการ' # หัวข้อบนแถบ Filter
    parameter_name = 'is_product'

    def lookups(self, request, model_admin):
        return (
            ('true', 'สินค้าเท่านั้น'),
            ('false', 'ไม่ใช่สินค้า (ค่าบริการ/อื่นๆ)'),
            ('all', 'แสดงทั้งหมด'),
        )

    def queryset(self, request, queryset):
        # ✅ กำหนด Logic การกรอง
        if self.value() == 'true':
            return queryset.filter(is_product=True)
        if self.value() == 'false':
            return queryset.filter(is_product=False)
        if self.value() == 'all':
            return queryset
        
        # 🎯 จุดสำคัญ: ถ้ายังไม่ได้เลือก (Default) ให้โชว์แค่สินค้า
        if self.value() is None:
            return queryset.filter(is_product=True)
        return queryset
    
class DatePeriodFilter(admin.SimpleListFilter):
    title = 'ช่วงเวลารายงาน'
    parameter_name = 'period'

    def lookups(self, request, model_admin):
        return (
            ('1year', 'ย้อนหลัง 1 ปี (Default)'),
            ('4months', 'ย้อนหลัง 4 เดือน'),
            ('1month', 'ย้อนหลัง 1 เดือน'),
        )

    def queryset(self, request, queryset):
        now = timezone.now()
        if self.value() == '1year':
            return queryset.filter(sales_items__sales_order__order_date__year=now.year)
        if self.value() == '4months':
            start_date = now - timedelta(days=120)
            return queryset.filter(sales_items__sales_order__order_date__gte=start_date)
        if self.value() == '1month':
            start_date = now - timedelta(days=30)
            return queryset.filter(sales_items__sales_order__order_date__gte=start_date)
        return queryset # Default จะไปจัดการใน get_queryset

# ✅ 1. Inline รายการสินค้า (แบบ Read-Only สำหรับหน้าการเงิน)
class PurchaseItemReadOnlyInline(UnfoldTabularInline):
    model = PurchaseItem
    extra = 0
    can_delete = False # ห้ามลบรายการ
    verbose_name = "🛒 รายการสินค้า (ตรวจสอบราคา)"
    verbose_name_plural = "🛒 รายการสินค้า (Read-Only)"
    
    # โชว์ครบ: สินค้า, จำนวน, ราคาต่อหน่วย (ที่ล็อกแล้ว), ราคารวมบรรทัด
    fields = ('product', 'quantity_ordered', 'unit_price', 'get_line_total')
    readonly_fields = ('product', 'quantity_ordered', 'unit_price', 'get_line_total')

    def get_line_total(self, obj):
        return f"{obj.total_price:,.2f}"
    get_line_total.short_description = "ราคารวม"

    def has_add_permission(self, request, obj=None): return False

# ✅ เพิ่มอันนี้เข้าไปครับ: ตารางแสดงรายการสินค้า (แบบดูได้อย่างเดียว)
class SalesItemReadOnlyInline(UnfoldTabularInline):
    model = SalesItem  # ชื่อ Model สินค้าฝั่งขาย (เช็คใน models.py ว่าชื่อนี้ไหม)
    extra = 0
    fields = ['product', 'quantity_ordered', 'sale_price', 'get_total_display', 'auto_produce']
    readonly_fields = ['product', 'quantity_ordered', 'sale_price', 'get_total_display', 'auto_produce']
    can_delete = False
    verbose_name = "📦 รายการสินค้าที่ขาย"
    verbose_name_plural = "รายการสินค้า"
    
    def has_add_permission(self, request, obj):
        return False
    
    def get_unit_price(self, obj):
        # ใช้ sale_price ตามที่เปรมบอก
        price = obj.product.sale_price if obj.product else 0 
        return f"{price:,.2f}"
    get_unit_price.short_description = "ราคาขาย (@)"

    # ✅ คำนวณยอดรวม (จำนวนที่สั่ง x ราคาขาย)
    def get_line_total(self, obj):
        price = obj.product.sale_price if obj.product else 0
        total = price * obj.quantity_ordered
        return f"{total:,.2f}"
    get_line_total.short_description = "รวมเงิน"

    def get_total_display(self, obj):
        # คำนวณ: จำนวน x ราคาขาย
        price = obj.sale_price or 0
        qty = obj.quantity_ordered or 0
        total = price * qty
        return f"{total:,.2f}"
    
    get_total_display.short_description = "ราคารวม"
    
def _cur_label(po):
    code = getattr(po, 'currency', 'THB') or 'THB'
    return CURRENCY_LABELS.get(code, code)


def _cur(po):
    """ต่อท้ายยอดเงินของใบสั่งซื้อด้วยสกุลเงิน (บาทไม่ต่อท้าย เหมือนเดิม)"""
    code = getattr(po, 'currency', 'THB') or 'THB'
    return '' if code == 'THB' else f" {CURRENCY_LABELS.get(code, code)}"


# ✅ 2. Inline การจ่ายเงิน และการรับเงิน (บันทึกยอดได้เรื่อยๆ)
class PurchasePaymentInlineForm(forms.ModelForm):
    """ใบสั่งซื้อสกุลต่างประเทศ: ต้องกรอก ExRate ตอนจ่ายเองทุกครั้ง (ไม่ดึงเรทของใบ/ครั้งก่อน) — บาท = 1"""
    class Meta:
        model = PurchasePaymentLog
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        po = getattr(self.instance, 'purchase_order', None) if self.instance.purchase_order_id else None
        po = po or getattr(self, 'parent_po', None)
        if po is None or not self.has_changed():
            return cleaned
        if po.currency == 'THB':
            cleaned['exchange_rate'] = Decimal('1')
        else:
            rate = cleaned.get('exchange_rate')
            if not rate or rate == 1:
                self.add_error('exchange_rate', f"กรอก ExRate ตอนจ่าย (บาทต่อ 1 {CURRENCY_LABELS.get(po.currency, po.currency)})")
        return cleaned


class PurchasePaymentInline(UnfoldTabularInline):
    model = PurchasePaymentLog
    form = PurchasePaymentInlineForm
    extra = 1
    verbose_name = "💰 บันทึกการจ่ายเงิน"
    verbose_name_plural = "💰 ประวัติการจ่ายเงิน (Payments)"
    # ExRate ต่อจากยอดที่จ่าย: ยอดเป็นสกุลของใบสั่งซื้อ, สมุดบัญชีลงบาท = ยอด x เรท (ค่าเริ่มต้น = เรทของใบ)
    # สินค้า: ติ๊กออกเมื่อเป็นค่าขนส่ง/ค่าอื่น — ไม่นับเป็นยอดซื้อตอนคำนวณค่าคอมมิชชั่น (A8)
    fields = ('amount', 'exchange_rate', 'bank_account', 'is_product', 'notes', 'payment_date', 'user')
    autocomplete_fields = ['bank_account']
    readonly_fields = ('user',)

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        if obj is not None:
            amount = formset.form.base_fields.get('amount')
            rate = formset.form.base_fields.get('exchange_rate')
            if amount is not None:
                amount.label = f"ยอดที่จ่าย ({CURRENCY_LABELS.get(obj.currency, obj.currency)})"
            if rate is not None:
                rate.initial = None  # ไม่เติมเรทของใบให้ — ต้องกรอกเรทตอนจ่ายเอง
                if obj.currency == 'THB':  # บาท = เรท 1 แก้ไม่ได้ — disabled: เบราว์เซอร์ไหนก็พิมพ์ไม่ได้ และไม่รับค่าที่ส่งมา
                    rate.initial = Decimal('1')
                    rate.disabled = True
                    rate.widget.attrs.update({'style': 'background:#f1f5f9;'})
            formset.form.parent_po = obj
        return formset


class SalesPaymentInline(UnfoldTabularInline):
    model = SalesPayment
    extra = 1
    verbose_name = "💰 รายการรับเงิน"
    verbose_name_plural = "ประวัติการรับเงิน (กรอกเองกรณีแบ่งจ่าย / หรือกด Action หน้ารวมเพื่อรับเต็มจำนวน)"
    fields = ('payment_date', 'amount', 'bank_account', 'remark', 'evidence')
    autocomplete_fields = ['bank_account']
    readonly_fields = ('get_status_from_logs',)

    def get_status_from_logs(self, obj):
        # ใช้ prefetch_related จาก get_queryset แทนการ query ใหม่ต่อแถว
        logs = obj.sales_order.delivery_logs.all()
        confirmed = any(getattr(log, 'is_revenue_confirmed', False) for log in logs)
        return "ยืนยันแล้วจากหน้า A5" if confirmed else "รอยืนยัน"
    get_status_from_logs.short_description = "สถานะรับเงิน"

    def has_change_permission(self, request, obj=None):
        # 🎯 ถ้าใบสั่งขายนี้มียอดที่คอนเฟิร์มใน A5 แล้ว ห้ามแก้หน้า A4
        if obj:
            from .models import SalesDeliveryLog # 👈 Import มาใช้ตรงๆ
            already_confirmed = SalesDeliveryLog.objects.filter(
                sales_order=obj, 
                is_revenue_confirmed=True
            ).exists()
            
            if already_confirmed:
                return False
        return True
    
# ---------------------------------------------------------
# 1. รายการสั่งซื้อ (ค้างรับ) -> ใช้ po_number และติดลบ
# ---------------------------------------------------------
class PendingPurchaseInline(UnfoldTabularInline):
    model = PurchaseItem
    fields = ['get_ref_no', 'quantity_ordered', 'quantity_received', 'get_pending']
    readonly_fields = fields
    extra = 0
    can_delete = False
    verbose_name = "🛒 รายการสั่งซื้อ (ค้างรับ)"
    verbose_name_plural = "🛒 รายการสั่งซื้อค้างรับ"

    def get_queryset(self, request):
        return super().get_queryset(request).filter(
            quantity_ordered__gt=F('quantity_received')
        ).exclude(
            purchase_order__status__in=['Received', 'Completed', 'Cancelled']
        )

    def get_ref_no(self, obj):
        # ✅ แก้จาก obj.order เป็น obj.purchase_order ตามโครงสร้างเปรม
        return obj.purchase_order.po_number 
    get_ref_no.short_description = "PO No."

    def get_pending(self, obj):
        diff = obj.quantity_ordered - obj.quantity_received
        return format_html('<b style="color:#dc3545;">-{}</b>', diff)
    get_pending.short_description = "ขาดรับ"

    def has_add_permission(self, request, obj=None): return False

# ---------------------------------------------------------
# 2. รายการผลิต (ค้างผลิต) -> ใช้ pd_number
# ---------------------------------------------------------
class PendingProductionInline(UnfoldTabularInline):
    model = ProductionOrder
    fields = ['pd_number', 'quantity_planned', 'quantity_actual', 'get_pending']
    readonly_fields = fields
    extra = 0
    can_delete = False
    verbose_name = "🔨 รายการผลิต (ค้างผลิต)"
    verbose_name_plural = "🔨 รายการผลิตค้างผลิต"

    def get_queryset(self, request):
        return super().get_queryset(request).filter(
            quantity_planned__gt=F('quantity_actual') # ✅ ยังไม่ครบจำนวน
        ).exclude(
            status__in=['Finished', 'Completed', 'Cancelled'] # ✅ และยังไม่จบงาน/ยกเลิก
        )

    def get_pending(self, obj):
        diff = obj.quantity_planned - obj.quantity_actual
        return format_html('<b style="color:#dc3545;">-{}</b>', diff)
    get_pending.short_description = "ขาดผลิต"

    def has_add_permission(self, request, obj=None): return False

# ---------------------------------------------------------
# 3. รายการขาย (ค้างส่ง) -> ใช้ so_number
# ---------------------------------------------------------
class PendingSaleInline(UnfoldTabularInline):
    model = SalesItem
    fields = ['sales_order_link','quantity_ordered', 'quantity_shipped', 'get_pending','order_status']
    readonly_fields = fields
    extra = 0
    can_delete = False
    verbose_name = "📦 รายการขาย (ค้างส่ง)"
    verbose_name_plural = "📦 รายการขายค้างส่ง"

    def get_queryset(self, request):
        # ✅ กรองเฉพาะ:
        # 1. ยอดที่สั่งซื้อต้อง "มากกว่า" ยอดที่ส่งไปแล้ว (ยังมีของค้างส่ง)
        # 2. สถานะใบสั่งขายต้องไม่ใช่ 'Shipped' (ส่งครบ), 'Completed' (ปิดงาน), หรือ 'Cancelled' (ยกเลิก)
        return super().get_queryset(request).filter(
            quantity_ordered__gt=F('quantity_shipped')
        ).exclude(
            sales_order__status__in=['Completed', 'Cancelled']
        )

    def get_pending(self, obj):
        diff = obj.quantity_ordered - obj.quantity_shipped
        return format_html('<b style="color:#dc3545;">-{}</b>', diff)
    get_pending.short_description = "ขาดส่ง"

    def has_add_permission(self, request, obj=None): return False


    # ✅ แถม: ฟังก์ชันโชว์สถานะของใบสั่งขายในตาราง
    def order_status(self, obj):
        status = obj.sales_order.status
        colors = {
            'Draft': '#6c757d',
            'Confirmed': '#007bff',
            'Partially Shipped': '#ffc107',
        }
        color = colors.get(status, '#000')
        return format_html('<b style="color: {};">{}</b>', color, status)
    order_status.short_description = "สถานะใบสั่ง"

    # ✅ แถม: ฟังก์ชันคลิกที่เลขที่ใบสั่งแล้วกระโดดไปหน้าแก้ไขได้เลย
    def sales_order_link(self, obj):
        from django.urls import reverse
        url = reverse("admin:stocks_salesorder_change", args=[obj.sales_order.id])
        return format_html('<a href="{}">{}</a>', url, obj.sales_order.so_number)
    sales_order_link.short_description = "เลขที่ใบสั่งขาย"

# --- Inlines ---
# ---------------------------------------------------------
# Inline สำหรับจัดการหลายบาร์โค้ดในหน้าเดียว
# ---------------------------------------------------------
class ProductBarcodeInline(UnfoldTabularInline):
    model = ProductBarcode
    extra = 1  # จะมีช่องว่างให้เติม 1 ช่องเสมอ และมีปุ่ม + เพิ่มได้เรื่อยๆ
    verbose_name = "บาร์โค้ดสินค้า"
    verbose_name_plural = "บาร์โค้ดทั้งหมดของสินค้านี้"

def sales_contract_filter(request):
    """autocomplete สินค้า/บาร์โค้ดในใบสั่งขาย: js/sales_order_customer_filter.js แนบ customer_id ของลูกค้าที่เลือกอยู่
    คืน queryset สัญญาราคาของลูกค้า ถ้าลูกค้าติ๊ก "จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น" (ไม่กรอง = None)"""
    customer_id = (request.GET.get('customer_id') or '').strip()
    if request.GET.get('model_name') != 'salesitem' or not customer_id.isdigit():
        return None
    if not Customer.objects.filter(pk=customer_id, sell_contract_only=True).exists():
        return None
    return CustomerProductContract.objects.filter(customer_id=customer_id)


@admin.register(ProductBarcode)
class ProductBarcodeAdmin(UnfoldModelAdmin):
    search_fields = ['code', 'product__name', 'unit_name']
    list_display = ['code', 'product', 'unit_name', 'conversion_factor']
    autocomplete_fields = ['product']

    # 🎯 กรอง Autocomplete ของช่อง barcode_obj ถ้ามี material_id/product_id แนบมา
    # (เดิม BOM ส่งมาเพื่อจำกัดบาร์โค้ด — เลิกใช้แล้ว ให้เลือกบาร์โค้ดสินค้าอื่นได้ แล้ว product_barcode_sync.js เปลี่ยนวัตถุดิบตาม)
    def get_search_results(self, request, queryset, search_term):
        queryset, use_distinct = super().get_search_results(request, queryset, search_term)
        if 'autocomplete' in request.path:
            material_id = (request.GET.get('material_id') or request.GET.get('product_id') or '').strip()
            if material_id:
                queryset = queryset.filter(product_id=material_id)
            # O2 ใบสั่งผลิต: เฉพาะบาร์โค้ดของสินค้าที่มี BOM / เลือกสินค้าแล้ว = ตัวเลือกและลำดับตาม production_barcode_choices
            if request.GET.get('model_name') in ('productionorder', 'machineproductcapacity'):
                queryset = queryset.filter(product__has_bom=True)
                if material_id.isdigit():
                    ids = [b.pk for b in production_barcode_choices(int(material_id))]
                    queryset = queryset.filter(pk__in=ids).order_by(
                        Case(*[When(pk=pk, then=Value(i)) for i, pk in enumerate(ids)],
                             default=Value(len(ids)), output_field=IntegerField()))
            # ใบสั่งซื้อ: เหมือนช่องสินค้า — เฉพาะบาร์โค้ดของสินค้าที่ supplier นี้ขาย + รายการที่ไม่ใช่สต็อก
            # (purchase_order_supplier_filter.js แนบ supplier_id ที่เลือกอยู่ในหน้ามา)
            supplier_id = request.GET.get('supplier_id', '').strip()
            if supplier_id.isdigit():
                from django.db.models import Q
                queryset = queryset.filter(Q(product__product_suppliers__supplier_id=supplier_id)
                                           | Q(product__is_product=False)).distinct()
            # ใบสั่งขาย: ลูกค้าติ๊ก "จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น" -> เฉพาะบาร์โค้ดที่มีราคาสัญญา
            # (สัญญาที่ไม่ระบุบาร์โค้ด = ทุกบาร์โค้ดของสินค้านั้น) + รายการที่ไม่ใช่สต็อก
            contracts = sales_contract_filter(request)
            if contracts is not None:
                queryset = queryset.filter(
                    models.Q(pk__in=contracts.exclude(barcode__isnull=True).values('barcode_id'))
                    | models.Q(product_id__in=contracts.filter(barcode__isnull=True).values('product_id'))
                    | models.Q(product__is_product=False)).distinct()
        return queryset, use_distinct

class ProductSupplierForm(forms.ModelForm):
    """ราคา Supplier: สกุลบาท = เรท 1 ล็อกตั้งแต่ตอนเปิดหน้า (เปลี่ยนสกุลเงินแล้ว js/currency_rate.js ปลด/ล็อกให้)"""
    class Meta:
        model = ProductSupplier
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        currency = (self.data.get(self.add_prefix('currency')) if self.is_bound
                    else self.initial.get('currency', self.instance.currency)) or 'THB'
        if currency == 'THB' and 'exchange_rate' in self.fields:
            self.fields['exchange_rate'].widget.attrs.update({'readonly': True, 'style': 'background:#f1f5f9;'})

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get('currency') or 'THB') == 'THB':
            cleaned['exchange_rate'] = Decimal('1')
        return cleaned


class ProductSupplierInline(UnfoldTabularInline):
    model = ProductSupplier
    form = ProductSupplierForm
    extra = 1
    # ราคา + สกุลเงิน + ExRate (บาท = ล็อกเรทเป็น 1 — js/currency_rate.js) ต้นทุนเทียบเป็นบาท = ราคา x เรท
    fields = ('supplier', 'supplier_sku', 'latest_buy_price', 'currency', 'exchange_rate')

class SupplierProductInline(UnfoldTabularInline):
    model = ProductSupplier
    form = ProductSupplierForm
    extra = 1
    autocomplete_fields = ['product']
    fields = ('product', 'supplier_sku', 'latest_buy_price', 'currency', 'exchange_rate')

from django import forms # อย่าลืม import forms ไว้ด้านบนนะครับ

class BOMIngredientForm(forms.ModelForm):
    class Meta:
        model = BOMIngredient
        fields = '__all__'
        widgets = {
            # 🎯 บังคับให้ช่อง Quantity รับทศนิยม 4 ตำแหน่ง และขยับทีละ 0.0001
            'quantity': forms.NumberInput(attrs={'step': '0.0001', 'style': 'width: 150px;'}),
        }


class BOMIngredientInline(UnfoldTabularInline):
    model = BOMIngredient
    form = BOMIngredientForm # ✅ เอา Form ที่เราสร้างมาใส่ตรงนี้ครับ
    fields = ('material', 'barcode_obj', 'quantity', 'get_unit_display', 'is_scrap')
    readonly_fields = ('get_unit_display',)
    autocomplete_fields = ['material', 'barcode_obj']
    extra = 1
    def get_unit_display(self, obj): return obj.get_unit
    get_unit_display.short_description = "หน่วย"

class PurchaseItemInline(UnfoldTabularInline):
    model = PurchaseItem
    # 🎯 เก็บความสามารถเดิมไว้: ช่วยให้ค้นหาชื่อสินค้าได้ไวขึ้น
    autocomplete_fields = ['product', 'barcode_obj']
    extra = 0

    # 🎯 กล่อง "ราคา/หน่วย" แสดงแค่ ~5 หลักก็พอ ไม่ต้องยืดเต็มคอลัมน์
    formfield_overrides = {
        # step 0.0001 ให้ตรงกับ decimal_places=4 ของ unit_price (ไม่งั้น browser ไม่ยอมให้กรอก 4 ตำแหน่ง)
        models.DecimalField: {'widget': forms.NumberInput(attrs={'style': 'width: 90px;', 'step': '0.0001'})},
    }

    # 🎯 จัดเรียงคอลัมน์ใหม่ตามที่เปรมต้องการ
    fields = [
        'barcode_obj',
        'product',
        'quantity_unit',
        'quantity_ordered',
        'quantity_received',
        'get_pending',     # ✅ คอลัมน์ "ขาดรับ"
        'unit_price',
        'total_price'      # ✅ คอลัมน์ "ราคารวม"
    ]

    # 🎯 ป้องกันการแก้เลขที่ระบบควรคำนวณเอง (quantity_ordered คำนวณอัตโนมัติจาก quantity_unit x หน่วยบาร์โค้ด)
    readonly_fields = ['quantity_ordered', 'quantity_received', 'get_pending', 'total_price']

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "product":
            # 1. พยายามหา ID จากหลายๆ ช่องทาง (ป้องกันชื่อ ID เปลี่ยน)
            resolved = request.resolver_match
            object_id = None
            if resolved:
                object_id = resolved.kwargs.get('object_id') or resolved.kwargs.get('pk')

            if object_id:
                try:
                    from django.db.models import Q
                    # ✅ ใช้ self.parent_model แทนการระบุชื่อตรงๆ จะปลอดภัยกว่าค่ะ
                    parent_obj = self.parent_model.objects.get(pk=object_id)
                    
                    if parent_obj.supplier:
                        # ✅ กรองสินค้า: 
                        # - เป็นสินค้าที่ Supplier นี้ขาย (ผ่าน product_suppliers)
                        # - หรือ เป็นรายการที่ไม่ใช่สินค้า (is_product=False)
                        kwargs["queryset"] = Product.objects.filter(
                            Q(product_suppliers__supplier=parent_obj.supplier) | 
                            Q(is_product=False)
                        ).distinct()
                    
                except Exception as e:
                    # ถ้ามี Error ให้มันพ่นออกมาใน Console เปรมจะได้เห็นค่ะ
                    print(f"🚨 Filter Error: {e}")
            
            # 💡 ถ้าเป็นหน้า "เพิ่มใหม่" (Add Mode) ซึ่งไม่มี ID 
            # ปกติ Django จะโชว์หมด เพราะมันยังไม่รู้ว่าเปรมจะเลือก Supplier คนไหน
            # ถ้าเปรมอยากให้มันว่างไว้ก่อนจนกว่าจะเลือก ให้ใส่บรรทัดนี้ค่ะ (แต่ต้องกด Save รอบนึงก่อนนะ)
            # elif not object_id:
            #     kwargs["queryset"] = Product.objects.none()

        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    def get_pending(self, obj):
        # ตรวจสอบค่าว่างก่อนคำนวณป้องกัน Error
        qty_ordered = obj.quantity_ordered or 0
        qty_received = obj.quantity_received or 0
        
        diff = qty_ordered - qty_received
        
        if diff > 0:
            # ✅ แสดงยอดติดลบสีแดง (-X) สำหรับยอดที่ยังขาดรับ
            return format_html('<b style="color:#dc3545;">-{}</b>', diff)
        return 0
    
    get_pending.short_description = "ขาดรับ"

class PurchaseReceiptLogInline(UnfoldTabularInline):
    model = PurchaseReceiptLog
    extra = 1
    autocomplete_fields = ['barcode_obj']
    fields = ('barcode_obj', 'product', 'supplier_invoice', 'quantity_received', 'user', 'notes', 'received_date')
    readonly_fields = ('user', 'received_date')

    formfield_overrides = {
        models.CharField: {'widget': TextInput(attrs={'style': 'width: 120px;', 'placeholder': 'เลขใบส่งของ'})},
        models.TextField: {'widget': TextInput(attrs={'style': 'width: 200px;', 'placeholder': 'หมายเหตุ'})},
        # 🎯 กล่อง "รับสะสม" ให้ยาวพอสำหรับ 7 หลัก เท่ากับตอนเปิดรายการสั่งซื้อ
        models.PositiveIntegerField: {'widget': forms.NumberInput(attrs={'style': 'width: 110px;'})},
    }

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "product":
            resolved = request.resolver_match
            if resolved and 'object_id' in resolved.kwargs:
                po_id = resolved.kwargs['object_id']
                ordered_ids = list(
                    PurchaseItem.objects.filter(purchase_order_id=po_id)
                    .order_by('id').exclude(product=None)
                    .values_list('product_id', flat=True)
                )
                seen = set()
                unique_ids = [x for x in ordered_ids if not (x in seen or seen.add(x))]
                if unique_ids:
                    preserved = Case(*[When(pk=pk, then=pos) for pos, pk in enumerate(unique_ids)])
                    kwargs["queryset"] = Product.objects.filter(pk__in=unique_ids).order_by(preserved)
                else:
                    kwargs["queryset"] = Product.objects.none()
        formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == 'product':
            formfield.widget.attrs['style'] = 'width: 300px;'
        return formfield

    def _lock_reason(self, po):
        if po is None:
            return None
        if po.status == 'Cancelled':
            return "ใบสั่งซื้อถูกยกเลิก"
        if po.status == 'Completed':
            return "ใบสั่งซื้อปิดงานแล้ว"
        # ไม่ล็อกตอน "จ่ายเงินครบแล้ว" เพราะ PO ต่างประเทศมักจ่ายครบก่อนของมาถึง ต้องยังรับของได้
        return None

    def has_add_permission(self, request, obj=None):
        if self._lock_reason(obj): return False
        return super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if self._lock_reason(obj): return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if self._lock_reason(obj): return False
        return super().has_delete_permission(request, obj)

class SalesItemContractFormSet(forms.BaseInlineFormSet):
    """ลูกค้าติ๊ก "จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น" -> รายการขายที่ไม่มีราคาสัญญากับลูกค้านี้บันทึกไม่ได้ (ขึ้นที่แถวนั้น)
    ตรวจเฉพาะแถวใหม่/แถวที่เปลี่ยนสินค้า และทุกแถวถ้าเปลี่ยนลูกค้า — ใบเก่าที่ไม่ได้แตะยังบันทึกได้เหมือนเดิม
    กฎเดียวกับตัวเลือกในช่อง (sales_contract_filter): บาร์โค้ดในสัญญา / สินค้าในสัญญาที่ไม่ระบุบาร์โค้ด / รายการที่ไม่ใช่สต็อก"""

    def clean(self):
        super().clean()
        so = self.instance
        customer = getattr(so, 'customer', None) if so.customer_id else None
        if customer is None or not customer.sell_contract_only:
            return
        old_customer = (SalesOrder.objects.filter(pk=so.pk).values_list('customer_id', flat=True).first()
                        if so.pk else None)
        customer_changed = bool(so.pk) and old_customer != so.customer_id
        contracts = CustomerProductContract.objects.filter(customer=customer)
        barcode_ids = set(contracts.exclude(barcode__isnull=True).values_list('barcode_id', flat=True))
        product_ids = set(contracts.filter(barcode__isnull=True).values_list('product_id', flat=True))
        for form in self.forms:
            data = getattr(form, 'cleaned_data', None)
            if not data or data.get('DELETE'):
                continue
            barcode, product = data.get('barcode_obj'), data.get('product')
            if barcode is None and product is None:
                continue
            if not (form.instance.pk is None or customer_changed
                    or {'barcode_obj', 'product'} & set(form.changed_data)):
                continue
            product = barcode.product if barcode is not None else product
            if (barcode is not None and barcode.pk in barcode_ids) or product.pk in product_ids \
                    or not product.is_product:
                continue
            form.add_error('barcode_obj' if barcode is not None else 'product',
                           f"ไม่มีราคาสัญญากับลูกค้า {customer.company_name} — ลบแถวนี้หรือเลือกสินค้าอื่น "
                           f"(หรือเอาติ๊ก \"จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น\" ที่ลูกค้าออก)")


class SalesItemInline(UnfoldTabularInline):
    model = SalesItem
    formset = SalesItemContractFormSet
    autocomplete_fields = ['barcode_obj', 'product', 'bom']
    extra = 1

    # 🎯 กล่อง "ราคาขาย" แสดงแค่ ~5 หลักก็พอ ไม่ต้องยืดเต็มคอลัมน์
    # step 0.0001 ให้ตรงกับ decimal_places=4 ของ sale_price (ไม่งั้น browser ไม่ยอมให้กรอก 4 ตำแหน่ง)
    formfield_overrides = {
        models.DecimalField: {'widget': forms.NumberInput(attrs={'style': 'width: 90px;', 'step': '0.0001'})},
    }

    def _is_locked(self, so):
        return so is not None and so.status in ('Completed', 'Cancelled')

    def has_add_permission(self, request, obj=None):
        if self._is_locked(obj): return False
        return super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if self._is_locked(obj): return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if self._is_locked(obj): return False
        return super().has_delete_permission(request, obj)

    # product ต้องเอาออกจาก readonly_fields เพื่อให้เปรมเลือกเองได้กรณีไม่มีบาร์โค้ด
    readonly_fields = ('quantity_ordered', 'get_unit_name_display','get_total_display')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('product', 'barcode_obj', 'bom')

    # 1. เรียงลำดับคอลัมน์จากซ้ายไปขวา
    fields = [
        'barcode_obj', 
        'product', 
        'quantity_unit',
        'get_unit_name_display',
        'quantity_ordered', 
        'sale_price',        # ✅ ใส่ตรงนี้เพื่อให้ "แก้ไขได้" (ห้ามใส่ใน readonly_fields)
        'get_total_display', # 🔒 ใส่ตรงนี้เพื่อโชว์ผลลัพธ์ (ต้องใส่ใน readonly_fields ด้วย)
        'bom',               # เลือกสูตรผลิต (ระบบเลือกให้อัตโนมัติในเบื้องต้น)
        'auto_produce',      # 🔘 Checkbox อยู่ท้ายสุดตามที่เปรมต้องการ
    ]
    def get_unit_name_display(self, obj):
        if obj.barcode_obj and obj.barcode_obj.conversion_factor > 1:
            return obj.barcode_obj.unit_name
        return "ชิ้น(ปกติ)"
    get_unit_name_display.short_description = "หน่วยขาย"

    # 3. สร้างฟังก์ชันคำนวณราคารวม (Quantity * Sale Price)
    def get_total_display(self, obj):
        if obj.quantity_ordered and obj.sale_price:
            total = obj.quantity_ordered * obj.sale_price
            return f"{total:,.2f}"
        return "0.00"
    get_total_display.short_description = "ราคารวม"

class SalesDeliveryLogForm(forms.ModelForm):
    """
    ใช้ text input สำหรับรหัสบาร์โค้ด แทน dropdown
    - แถวใหม่: กรอก barcode code → validate server-side → บันทึก FK
    - แถวที่ save แล้ว: แสดง code แบบ readonly ห้ามแก้
    """
    barcode_code = forms.CharField(
        label='บาร์โค้ด',
        required=False,
        widget=forms.TextInput(attrs={
            'placeholder': 'กรอกรหัสบาร์โค้ด',
            'autocomplete': 'off',
            'class': 'barcode-code-input',
            'style': 'width: 180px;',
        })
    )

    class Meta:
        model = SalesDeliveryLog
        exclude = ['barcode_obj']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.barcode_obj:
            # row ที่ save แล้ว → แสดง code เดิม + readonly
            self.fields['barcode_code'].initial = self.instance.barcode_obj.code
            self.fields['barcode_code'].widget.attrs.update({
                'readonly': True,
                'style': 'width: 180px; background:#f3f4f6; color:#374151;',
            })

    def clean(self):
        cleaned = super().clean()
        # row ที่ save แล้ว → ใช้ barcode เดิม ไม่ต้องแปลง
        if self.instance.pk and self.instance.barcode_obj:
            self._resolved_barcode = self.instance.barcode_obj
            return cleaned

        code = (cleaned.get('barcode_code') or '').strip()
        if not code:
            self._resolved_barcode = None
            return cleaned

        try:
            barcode = ProductBarcode.objects.get(code=code)
        except ProductBarcode.DoesNotExist:
            self.add_error('barcode_code', 'ไม่พบบาร์โค้ดนี้ในระบบ')
            self._resolved_barcode = None
            return cleaned

        # ตรวจว่า barcode นี้อยู่ใน SO ด้วย (ถ้า so_id ถูก inject มา)
        so_id = getattr(self.__class__, '_so_id', None)
        if so_id:
            in_so = SalesItem.objects.filter(
                sales_order_id=so_id, barcode_obj=barcode
            ).exists()
            if not in_so:
                self.add_error('barcode_code', 'บาร์โค้ดนี้ไม่อยู่ในรายการสั่งขายนี้')
                self._resolved_barcode = None
                return cleaned

        self._resolved_barcode = barcode
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        barcode = getattr(self, '_resolved_barcode', None)
        if barcode:
            instance.barcode_obj = barcode
        elif self.instance.pk and self.instance.barcode_obj:
            instance.barcode_obj = self.instance.barcode_obj
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class SalesDeliveryLogInline(UnfoldTabularInline):
    # 🎯 แถวใหม่สร้างผ่าน "checklist ส่งของ" ที่หัวเอกสารเท่านั้นแล้ว (ดู SalesOrderAdmin.ship_batch_view)
    # ไม่ใช้ปุ่ม "Add another" ของ inline นี้อีกต่อไป — เพราะ Django formset ปฏิบัติกับแถวที่เพิ่ม
    # มาแบบ dynamic (ไม่ได้มีอยู่ตั้งแต่หน้าโหลดครั้งแรก) เป็น "extra form" เสมอ ไม่สนใจค่า -id ที่
    # ส่งมาเลย ต่อให้ auto-save ผูก id ถูกต้องแค่ไหนก็ตาม พอกด Save ทั้งหน้า Django ก็ยังสร้างแถวใหม่
    # ซ้ำกับที่ auto-save สร้างไว้แล้วอยู่ดี (ไล่ debug กับเปรมจนเจอ root cause นี้) — extra=0 +
    # has_add_permission=False ตัดปัญหานี้ทั้งกระบวนตั้งแต่ต้นทาง ส่วนแก้ไข/ลบแถวที่มีอยู่แล้วยังทำ
    # ได้ปกติ (initial form ตัวจริง Django query instance จาก -id ถูกต้องอยู่แล้ว ไม่มีปัญหานี้)
    model = SalesDeliveryLog
    form = SalesDeliveryLogForm
    extra = 0
    fields = ('barcode_code', 'shipping_no', 'quantity_shipped', 'user', 'notes', 'shipped_date')
    readonly_fields = ('user',)
    formfield_overrides = {
        models.CharField: {'widget': TextInput(attrs={'style': 'width: 120px;', 'placeholder': 'เลขใบส่งของ'})},
        models.TextField: {'widget': TextInput(attrs={'style': 'width: 200px;', 'placeholder': 'หมายเหตุ'})},
        # 🎯 กล่อง "จำนวน" ให้ยาวพอสำหรับ 7 หลัก เท่ากับตอนเปิดรายการสั่งขาย
        models.PositiveIntegerField: {'widget': forms.NumberInput(attrs={'style': 'width: 110px;'})},
    }

    def get_queryset(self, request):
        # แถวรับคืนจากใบลดหนี้ไม่ใช่การส่งของ — จัดการที่เมนู A9 เท่านั้น
        return (super().get_queryset(request).filter(credit_note_item__isnull=True)
                .select_related('barcode_obj', 'user'))

    def get_formset(self, request, obj=None, **kwargs):
        """Inject so_id เข้า form class เพื่อ validate barcode ใน SO"""
        so_id = obj.pk if obj else None
        DynamicForm = type('SalesDeliveryLogForm', (SalesDeliveryLogForm,), {'_so_id': so_id})
        kwargs['form'] = DynamicForm
        return super().get_formset(request, obj, **kwargs)

    def _lock_reason(self, so):
        if so is None:
            return None
        if so.status == 'Cancelled':
            return "ใบสั่งขายถูกยกเลิก"
        if so.status == 'Completed':
            return "ใบสั่งขายปิดงานแล้ว"
        if so.delivery_logs.filter(
            Q(is_revenue_confirmed=True) | Q(is_dc_confirmed=True) | Q(is_rebate_confirmed=True)
        ).exists():
            return "มีรายการที่ยืนยันใน A5 แล้ว"
        return None

    def has_add_permission(self, request, obj=None):
        # เพิ่มแถวใหม่ผ่าน checklist ส่งของที่หัวเอกสารเท่านั้น (ดูคอมเมนต์บนคลาส)
        return False

    def has_change_permission(self, request, obj=None):
        if self._lock_reason(obj): return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if self._lock_reason(obj): return False
        return super().has_delete_permission(request, obj)

    def get_barcode_display(self, obj):
        return obj.barcode_obj.code if obj and obj.barcode_obj else '-'
    get_barcode_display.short_description = 'บาร์โค้ด'

    def get_fields(self, request, obj=None):
        if self._lock_reason(obj):
            return ('get_barcode_display', 'shipping_no', 'quantity_shipped', 'user', 'notes', 'shipped_date')
        return ('barcode_code', 'shipping_no', 'quantity_shipped', 'user', 'notes', 'shipped_date')

    def get_readonly_fields(self, request, obj=None):
        if self._lock_reason(obj):
            return ('get_barcode_display', 'shipping_no', 'quantity_shipped', 'user', 'notes', 'shipped_date')
        return ('user',)

class ProductionLogInline(UnfoldTabularInline):
    model = ProductionLog
    extra = 1
    fields = ('quantity_finished', 'user','notes', 'finished_date', 'plan_slot_display')
    readonly_fields = ('user', 'finished_date', 'plan_slot_display')
    formfield_overrides = {
        models.CharField: {'widget': TextInput(attrs={'style': 'width: 120px;', 'placeholder': 'เลขใบส่งของ'})},
        models.TextField: {'widget': TextInput(attrs={'style': 'width: 200px;', 'placeholder': 'หมายเหตุ'})},
    }

    @admin.display(description="จาก O5")
    def plan_slot_display(self, obj):
        # แถวที่มาจากช่อง "ผลิตได้" ใน O5 — แก้จำนวนตรงนี้ การ์ดใน O5 เปลี่ยนตาม (ลบแถว = ผลิตได้ 0)
        slot = obj.plan_slot if obj and obj.pk and obj.plan_slot_id else None
        if not slot:
            return '-'
        return format_html('<a href="/production-plan/?date={}" target="_blank">{} {}</a>',
                           slot.plan_date.isoformat(), slot.plan_date.strftime('%d/%m/%Y'), slot.machine.name)

# --- Helper ---
def color_diff(diff):
    color = "green" if diff >= 0 else "red"
    prefix = "+" if diff > 0 else ""
    return format_html('<span style="color: {}; font-weight: bold;">{}{}{}</span>', color, prefix, diff, " ชิ้น" if diff != 0 else "")

# --- Admin Registrations ---

@admin.register(Supplier)
class SupplierAdmin(DetailedHistoryMixin, DocumentLockMixin, UnfoldModelAdmin):
    list_display = ('company_name', 'contact_person', 'type')
    search_fields = ('company_name', 'contact_person', 'supplier_code')
    inlines = [SupplierProductInline]

    class Media:
        js = ('js/currency_rate.js',)

class ProductBarcodeAdmin(ExportToExcelMixin, UnfoldModelAdmin):
    # 🎯 ตัวนี้แหละคือ "หัวใจ" ที่จะแก้ Error E039
    search_fields = ['code', 'product__name','product__tags__name']
    list_display = ('code', 'product', 'conversion_factor', 'unit_name', 'get_forecast_stock')
    list_filter = (
        ('product__tags', AutocompleteSelectMultipleFilter), # กรองตามกลุ่มสินค้าที่หน้า W1
    )
    list_filter_submit = True
    actions = ['export_to_excel']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('product')


class ProductStockInline(UnfoldTabularInline):
    # โชว์เฉพาะคลังที่ไม่ใช่คลังหลัก (ดู get_inline_instances ใน WarehouseAdmin)
    # สต๊อกตรงนี้แก้ไข/เพิ่มลบโดยตรงไม่ได้ ต้องผ่านเอกสารโอนย้ายคลังเท่านั้น
    model = ProductStock
    extra = 0
    can_delete = False
    fields = ('code_display', 'name_display', 'quantity', 'buy_price_display', 'sale_price_display')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('product').filter(quantity__gt=0)

    @admin.display(description="รหัส")
    def code_display(self, obj):
        return obj.product.latest_barcode

    @admin.display(description="ชื่อสินค้า")
    def name_display(self, obj):
        return obj.product.name

    @admin.display(description="ต้นทุน")
    def buy_price_display(self, obj):
        return obj.product.buy_price

    @admin.display(description="ราคาขาย")
    def sale_price_display(self, obj):
        return obj.product.sale_price


@admin.register(Warehouse)
class WarehouseAdmin(UnfoldModelAdmin):
    list_display = ('name', 'type', 'is_default')
    list_filter = ('type',)
    search_fields = ('name',)
    inlines = [ProductStockInline]

    def get_inline_instances(self, request, obj=None):
        # คลังหลักใช้ Product.stock_quantity ตรงๆ ไม่มีแถวใน ProductStock เลย จึงไม่ต้องโชว์ inline
        if obj is None or obj.is_default:
            return []
        return super().get_inline_instances(request, obj)


@admin.register(StockTransfer)
class StockTransferAdmin(UnfoldModelAdmin):
    list_display = ('transfer_number', 'transfer_date', 'product', 'quantity', 'from_warehouse', 'to_warehouse', 'created_by')
    list_filter = ('from_warehouse', 'to_warehouse', 'transfer_date')
    search_fields = ('transfer_number', 'product__name', 'product__barcodes__code')
    autocomplete_fields = ['product']
    readonly_fields = ('transfer_number',)
    # ปิด action "ลบที่เลือก" เพราะเป็น bulk queryset.delete() ที่ไม่เรียก StockTransfer.delete()
    # ต่อรายการ (จะไม่คืนสต๊อกให้ทำให้ยอดคลังเพี้ยน) ต้องลบทีละใบผ่านหน้ายืนยันลบเท่านั้น
    actions = None

    def get_readonly_fields(self, request, obj=None):
        ro = list(self.readonly_fields)
        if obj is not None:
            # ล็อกฟิลด์หลักหลังบันทึกแล้ว เพราะการแก้ไขจะไม่ไปปรับสต๊อกที่ตัดไปแล้วให้อัตโนมัติ
            ro += ['product', 'quantity', 'from_warehouse', 'to_warehouse']
        return ro

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


def _normalize_history_date(d):
    """แปลงวันที่ (DateField หรือ DateTimeField หรือ None) ให้เป็น datetime แบบมี timezone เดียวกันหมด
    เพื่อให้เรียงลำดับ/แสดงผลในตารางประวัติได้โดยไม่พังตอนเทียบ date กับ datetime"""
    if d is None:
        return timezone.make_aware(datetime.datetime.min, timezone.get_default_timezone())
    if isinstance(d, datetime.datetime):
        return timezone.make_aware(d, timezone.get_default_timezone()) if timezone.is_naive(d) else d
    return timezone.make_aware(datetime.datetime.combine(d, datetime.time.min), timezone.get_default_timezone())


def build_product_history_rows(product):
    """
    รวมประวัติความเคลื่อนไหวทั้งหมดของสินค้าชิ้นนี้เป็นรายการเดียว:
    ซื้อเข้า (PO), ขายออก (SO), ผลิตได้/ถูกใช้ผลิต (PD), ยกเลิก PO/SO, และแก้ไขข้อมูลสินค้า
    เรียงจากล่าสุดไปเก่าสุด
    """
    rows = []

    # 1. ซื้อเข้า — รับของตาม PO
    receipts = list(
        PurchaseReceiptLog.objects.filter(product=product)
        .select_related('purchase_order', 'purchase_order__supplier', 'barcode_obj')
    )
    po_ids = [r.purchase_order_id for r in receipts]
    # ราคาในใบเป็นสกุลของใบ (ราคาต่อชิ้น)
    po_price_map = {
        pi.purchase_order_id: pi.unit_price
        for pi in PurchaseItem.objects.filter(purchase_order_id__in=po_ids, product=product)
    }
    for r in receipts:
        po = r.purchase_order
        foreign_price = po_price_map.get(r.purchase_order_id) or Decimal('0')
        rate = po.exchange_rate or Decimal('1')
        # แสดงมูลค่าเป็นบาท (ราคาในใบ x เรทของใบ) — ใบสกุลต่างประเทศมียอดเดิมในวงเล็บต่อท้าย
        unit_price = foreign_price * rate
        # unit_price เป็นราคาต่อชิ้น (หน่วยหลัก) เสมอ — ต้องแปลง quantity_received เป็นชิ้นก่อนคูณ
        factor = getattr(r.barcode_obj, 'conversion_factor', 1) or 1
        qty_pieces = r.quantity_received * factor
        foreign_note = {}
        if po.currency != 'THB':
            code = CURRENCY_LABELS.get(po.currency, po.currency)
            rate_txt = f"{rate.normalize():f}"
            foreign_note = {
                'unit_price_note': f"({foreign_price:,.2f}{code} ExRate{rate_txt})",
                'total_value_note': f"({foreign_price * qty_pieces:,.2f}{code} ExRate{rate_txt})",
            }
        rows.append({
            **foreign_note,
            'date': r.received_date,
            'type': 'purchase',
            'type_label': '🛒 ซื้อเข้า (รับของ)',
            'ref_number': r.purchase_order.po_number,
            'ref_url': reverse('admin:stocks_purchaseorder_change', args=[r.purchase_order_id]),
            'quantity': qty_pieces,
            'unit_price': unit_price,
            'total_value': unit_price * qty_pieces,
            'party': str(r.purchase_order.supplier) if r.purchase_order.supplier_id else '-',
            'note': r.notes,
        })

    # 2. ขายออก — ส่งของตาม SO
    deliveries = (
        SalesDeliveryLog.objects.filter(product=product)
        .select_related('sales_order', 'sales_order__customer', 'credit_note_item__credit_note')
    )
    for d in deliveries:
        unit_price = (d.shipment_value / d.quantity_shipped) if d.quantity_shipped else Decimal('0')
        if d.credit_note_item_id:
            # รับคืนจากใบลดหนี้ — quantity_shipped/shipment_value ติดลบ => สต๊อกเข้า (ค่าบวก)
            cn = d.credit_note_item.credit_note
            type_key, type_label = 'credit_note', '↩️ รับคืน (ลดหนี้)'
            ref_number, ref_url = cn.cn_number, reverse('admin:stocks_creditnote_change', args=[cn.pk])
        else:
            type_key, type_label = 'sale', '📤 ขายออก (ส่งของ)'
            ref_number = d.sales_order.so_number
            ref_url = reverse('admin:stocks_salesorder_change', args=[d.sales_order_id])
        rows.append({
            'date': d.shipped_date,
            'type': type_key,
            'type_label': type_label,
            'ref_number': ref_number,
            'ref_url': ref_url,
            # ✅ ส่งของ = สต๊อกออก ต้องเป็นค่าลบ (เทมเพลตใช้เครื่องหมายตัดสีแดง/เขียว)
            'quantity': -d.quantity_shipped,
            'unit_price': unit_price,
            'total_value': -d.shipment_value,
            'party': str(d.sales_order.customer) if d.sales_order.customer_id else '-',
            'note': d.notes,
        })

    # 3. ผลิตได้ — สินค้าสำเร็จรูปเข้าสต็อกจากใบ PD (เฉพาะกรณีสินค้านี้คือสินค้าที่ผลิต)
    output_logs = (
        ProductionLog.objects.filter(production_order__product=product)
        .select_related('production_order', 'production_order__bom')
    )
    for log in output_logs:
        pd_order = log.production_order
        unit_cost = pd_order.bom.total_cost if pd_order.bom_id else (product.buy_price or Decimal('0'))
        rows.append({
            'date': log.finished_date,
            'type': 'production_out',
            'type_label': '🏭 ผลิตได้ (เข้าสต็อก)',
            'ref_number': pd_order.pd_number,
            'ref_url': reverse('admin:stocks_productionorder_change', args=[pd_order.pk]),
            'quantity': log.quantity_finished,
            'unit_price': unit_cost,
            'total_value': unit_cost * log.quantity_finished,
            'party': '-',
            'note': log.notes,
        })

    # 4. ถูกใช้ผลิต — สินค้านี้ถูกตัดสต็อกไปเป็นวัตถุดิบ/แพ็คเกจของใบ PD อื่น
    usage_logs = (
        ProductionLog.objects.filter(production_order__material_usages__raw_material=product)
        .select_related('production_order', 'production_order__product')
        .prefetch_related('production_order__material_usages')
        .distinct()
    )
    for log in usage_logs:
        pd_order = log.production_order
        if not pd_order.quantity_planned:
            continue
        usage = next(
            (u for u in pd_order.material_usages.all() if u.raw_material_id == product.pk), None
        )
        if not usage:
            continue
        ratio = Decimal(str(log.quantity_finished)) / Decimal(str(pd_order.quantity_planned))
        used_qty = usage.actual_qty_to_use * ratio
        unit_cost = product.buy_price or Decimal('0')
        rows.append({
            'date': log.finished_date,
            'type': 'production_use',
            'type_label': '🧪 ถูกใช้ผลิต (ตัดสต็อก)',
            'ref_number': pd_order.pd_number,
            'ref_url': reverse('admin:stocks_productionorder_change', args=[pd_order.pk]),
            'quantity': -used_qty,
            'unit_price': unit_cost,
            'total_value': -(used_qty * unit_cost),
            'party': '-',
            'note': f"ใช้ผลิต {pd_order.product.name}" if pd_order.product_id else '',
        })

    # 5. ยกเลิกใบสั่งซื้อ
    cancelled_pos = (
        PurchaseOrder.objects.filter(status='Cancelled', items__product=product)
        .distinct().select_related('supplier')
    )
    po_item_map = {
        pi.purchase_order_id: pi
        for pi in PurchaseItem.objects.filter(purchase_order__in=cancelled_pos, product=product)
    }
    for po in cancelled_pos:
        item = po_item_map.get(po.pk)
        qty = item.quantity_ordered if item else 0
        price = item.unit_price if item else Decimal('0')
        rows.append({
            'date': po.cancelled_at or po.order_date,
            'type': 'po_cancelled',
            'type_label': '❌ ยกเลิกใบสั่งซื้อ',
            'ref_number': po.po_number,
            'ref_url': reverse('admin:stocks_purchaseorder_change', args=[po.pk]),
            'quantity': qty,
            'unit_price': price,
            'total_value': qty * price,
            'party': str(po.supplier) if po.supplier_id else '-',
            'note': 'ยกเลิกใบสั่งซื้อ',
        })

    # 6. ยกเลิกใบสั่งขาย
    cancelled_sos = (
        SalesOrder.objects.filter(status='Cancelled', items__product=product)
        .distinct().select_related('customer')
    )
    so_item_map = {
        si.sales_order_id: si
        for si in SalesItem.objects.filter(sales_order__in=cancelled_sos, product=product)
    }
    for so in cancelled_sos:
        item = so_item_map.get(so.pk)
        qty = item.quantity_ordered if item else 0
        price = item.sale_price if item else Decimal('0')
        rows.append({
            'date': so.cancelled_at or so.order_date,
            'type': 'so_cancelled',
            'type_label': '❌ ยกเลิกใบสั่งขาย',
            'ref_number': so.so_number,
            'ref_url': reverse('admin:stocks_salesorder_change', args=[so.pk]),
            'quantity': qty,
            'unit_price': price,
            'total_value': qty * price,
            'party': str(so.customer) if so.customer_id else '-',
            'note': 'ยกเลิกใบสั่งขาย',
        })

    # 7. แก้ไขข้อมูลสินค้า (ของเดิม — ประวัติการเปลี่ยนแปลงรายละเอียดข้อมูล)
    content_type = ContentType.objects.get_for_model(Product)
    edits = LogEntry.objects.filter(
        content_type=content_type, object_id=str(product.pk)
    ).select_related('user')
    for e in edits:
        who = e.user.get_full_name() or e.user.username if e.user_id else '-'
        rows.append({
            'date': e.action_time,
            'type': 'edit',
            'type_label': '📝 แก้ไขข้อมูลสินค้า',
            'ref_number': '-',
            'ref_url': None,
            'quantity': None,
            'unit_price': None,
            'total_value': None,
            'party': who,
            'note': e.get_change_message(),
        })

    for row in rows:
        row['date'] = _normalize_history_date(row['date'])
    rows.sort(key=lambda r: r['date'], reverse=True)
    return rows


# ── C0. คาดการณ์ Stock — คำนวณจากอัตราการใช้จริงในอดีต (ยอดขาย + ยอดใช้ผลิต) ──
# หลักการ: แต่ละคอลัมน์ (weekly/2weekly/monthly/3monthly) ดูข้อมูลย้อนหลัง "4 เท่า" ของช่วงตัวเอง
# (weekly ย้อน 4 สัปดาห์, monthly ย้อน 4 เดือน, ...) แล้วหารด้วยจำนวนช่วงที่มีข้อมูลจริง — ถ้าประวัติ
# สินค้าไม่ยาวพอ (สินค้าใหม่) ก็หารด้วยจำนวนช่วงเท่าที่มีจริง หรือ "ขยายสัดส่วน" ขึ้นถ้ามีไม่ถึง 1 ช่วง
_FORECAST_MAX_LOOKBACK_DAYS = 90 * 4  # เผื่อคอลัมน์ 3monthly (ย้อน 4x = 360 วัน) ซึ่งเป็นช่วงยาวสุด

def _historical_usage_events(product, today):
    """คืน list ของ (date, จำนวนที่ถูกใช้เป็นชิ้น) รวมทั้งยอดขายและยอดใช้ผลิต ย้อนหลังสูงสุด 360 วัน"""
    cutoff = today - datetime.timedelta(days=_FORECAST_MAX_LOOKBACK_DAYS)
    events = []

    sales = SalesDeliveryLog.objects.filter(
        product=product, shipped_date__date__gte=cutoff
    ).select_related('barcode_obj')
    for s in sales:
        factor = getattr(s.barcode_obj, 'conversion_factor', 1) or 1
        events.append((s.shipped_date.date(), s.quantity_shipped * factor))

    # ยอดใช้ผลิต — ใช้ pattern เดียวกับ build_product_history_rows (usage_logs block ด้านบน)
    usage_logs = (
        ProductionLog.objects.filter(
            production_order__material_usages__raw_material=product,
            finished_date__date__gte=cutoff,
        )
        .select_related('production_order')
        .prefetch_related('production_order__material_usages')
        .distinct()
    )
    for log in usage_logs:
        po = log.production_order
        if not po.quantity_planned:
            continue
        usage = next((u for u in po.material_usages.all() if u.raw_material_id == product.pk), None)
        if not usage:
            continue
        ratio = Decimal(str(log.quantity_finished)) / Decimal(str(po.quantity_planned))
        events.append((log.finished_date.date(), usage.actual_qty_to_use * ratio))

    return events


def _forecast_for_period(events, today, period_days):
    """หาค่าคาดการณ์เฉลี่ยต่อ 1 ช่วง (period_days วัน) จากประวัติย้อนหลัง 4 เท่าของช่วงนั้น"""
    if not events:
        return 0
    lookback_target = period_days * 4
    earliest = min(e[0] for e in events)
    days_available = min((today - earliest).days, lookback_target)
    if days_available <= 0:
        return 0
    window_start = today - datetime.timedelta(days=days_available)
    total = sum(qty for d, qty in events if d >= window_start)
    periods_covered = Decimal(days_available) / Decimal(period_days)
    if periods_covered <= 0:
        return 0
    return int(round(total / periods_covered))


@admin.register(Product)
class ProductAdmin(ColumnTotalsMixin, DetailedHistoryMixin, ExportToExcelMixin, DocumentLockMixin, UnfoldModelAdmin):
    column_totals_auto_limit = 0  # คอลัมน์คำนวณหนักต่อแถว -> ให้กดคำนวณยอดรวมเอง
    list_display = ('name', 'display_tags', 'get_latest_barcode', 'get_buy_price_display', 'get_production_cost', 'sale_price', 'stock_quantity', 'min_stock', 'unit','get_total_stock_value', 'has_bom', 'created_by')
    list_filter = (
        ('category', AutocompleteSelectMultipleFilter),
        ('is_product', BooleanRadioFilter),
        ('tags', AutocompleteSelectMultipleFilter),
        ('has_bom', BooleanRadioFilter),
        ('suppliers', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    search_fields = ('name', 'barcodes__code','tags__name')
    inlines = [ProductBarcodeInline, ProductSupplierInline,PendingPurchaseInline, PendingProductionInline, PendingSaleInline]
    readonly_fields = ('created_by', 'updated_by', 'created_at', 'updated_at', 'auto_cost', 'buy_price', 'cost_source', 'sale_price')
    actions = ['export_to_excel', 'auto_fill_cost_price']
    fieldsets = (
        (None, {
            'fields': ('name', 'category', 'is_product', 'tags', 'has_bom', 'unit', 'stock_quantity', 'min_stock', 'production_lead_time', 'delivery_lead_time')
        }),
        ('💰 ต้นทุน & ราคาขาย', {
            'fields': (('auto_cost', 'manual_buy_price'), ('buy_price', 'cost_source'), ('sale_price',)),
            'description': (
                '<b>ต้นทุนอัตโนมัติ</b>: คำนวณจาก Supplier ราคาสูงสุด +15% (อ่านอย่างเดียว อัปเดตเองเมื่อบันทึก) &nbsp;|&nbsp; '
                '<b>ต้นทุนกำหนดเอง</b>: กรอกเพื่อ override — ถ้ามีค่า (&gt;0) ระบบจะใช้ค่านี้แทนอัตโนมัติเสมอ<br>'
                '<b>ต้นทุนที่ใช้จริง</b>: ถ้าไม่มีต้นทุนกำหนดเอง ระบบจะเทียบ "ต้นทุน BOM เฉลี่ย" (ถ้าติ๊กมี BOM) กับ "ต้นทุนอัตโนมัติ (Supplier+15%)" '
                'แล้วเลือกค่าที่ <b>สูงกว่า</b> มาใช้เป็นต้นทุนจริง (อ่านอย่างเดียว) — ดูที่มาได้จากช่อง "ที่มาต้นทุน" ด้านข้าง'
            ),
        }),
        ('ข้อมูลระบบ', {
            'classes': ('collapse',),
            'fields': ('created_by', 'updated_by', 'created_at', 'updated_at')
        }),
    )

    @admin.action(description="💰 คำนวณต้นทุน/ราคาขายอัตโนมัติ (อัพเดท)")
    def auto_fill_cost_price(self, request, queryset):
        updated_count = 0
        skipped_count = 0

        for obj in queryset.select_related('category').prefetch_related('product_suppliers'):
            if obj.recalc_cost_and_price():
                updated_count += 1
            else:
                skipped_count += 1

        self.message_user(
            request,
            f"คำนวณอัตโนมัติเสร็จ: อัปเดต {updated_count} รายการ, ข้าม {skipped_count} รายการ (ค่าที่คำนวณได้เท่ากับค่าเดิม หรือไม่มี category)",
            messages.SUCCESS,
        )

    # ✅ ใช้ตัวนี้แทน filter_horizontal หรือ filter_vertical ค่ะ
    autocomplete_fields = ['tags']

    # --- ให้การค้นหา ใช้ รูปแบบ และ หรือ ได้ ---
    def get_search_results(self, request, queryset, search_term):
        # 🎯 1. จัดการระบบ OR (|) ก่อน
        if '|' in search_term:
            import operator
            from django.db.models import Q
            from functools import reduce
            parts = [p.strip() for p in search_term.split('|') if p.strip()]
            q_objects = []
            for part in parts:
                q_part = Q()
                for field in self.search_fields:
                    q_part |= Q(**{f"{field}__icontains": part})
                q_objects.append(q_part)
            queryset = queryset.filter(reduce(operator.or_, q_objects)).distinct()
            use_distinct = False
        else:
            # ถ้าไม่มี | ให้ค้นหาปกติ
            queryset, use_distinct = super().get_search_results(request, queryset, search_term)

        # 🎯 2. จัดการระบบ Autocomplete สำหรับ PO (ล็อคตาม Supplier)
        if 'autocomplete' in request.path:
            from django.db.models import Q
            # F3 ประเภท "ใบสั่งผลิต": advance_order_rule_form.js แนบ has_bom=1 -> เหลือเฉพาะสินค้าที่ติ๊ก มีBOM
            if request.GET.get('model_name') == 'advanceorderrule' and request.GET.get('has_bom') == '1':
                queryset = queryset.filter(has_bom=True)
            # O2 ใบสั่งผลิต: ช่องสินค้า (และตัวกรองสินค้าในหน้ารายการ) เฉพาะสินค้าที่ติ๊ก มีBOM
            if request.GET.get('model_name') in ('productionorder', 'bom'):
                queryset = queryset.filter(has_bom=True)
            # ใบสั่งขาย: ลูกค้าติ๊ก "จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น" -> เฉพาะสินค้าที่มีราคาสัญญา + รายการที่ไม่ใช่สต็อก
            contracts = sales_contract_filter(request)
            if contracts is not None:
                queryset = queryset.filter(Q(pk__in=contracts.values('product_id')) | Q(is_product=False)).distinct()
            supplier_id = request.GET.get('supplier_id', '').strip()

            # ✅ วิธีหลัก: JS (purchase_order_supplier_filter.js) ส่ง supplier_id ของ supplier
            # ที่กำลังเลือกอยู่ในหน้ามาให้ตรงๆ ทำงานได้ทั้งหน้า "เพิ่มใหม่" (ยังไม่มี PO id)
            # และหน้าแก้ไข — ต่างจากวิธีเดิมที่ parse HTTP_REFERER ซึ่งใช้ไม่ได้เลยตอนเพิ่มใหม่
            if supplier_id:
                queryset = queryset.filter(
                    Q(product_suppliers__supplier_id=supplier_id) | Q(is_product=False)
                )
            else:
                # ↩️ fallback เดิม เผื่อ JS โหลดไม่ทัน/ถูกปิด — ใช้ได้เฉพาะหน้าแก้ไข PO ที่มีอยู่แล้ว
                referer = request.META.get('HTTP_REFERER', '')
                if 'purchaseorder' in referer:
                    import re
                    match = re.search(r'purchaseorder/(\d+)/change/', referer)
                    if match:
                        po_id = match.group(1)
                        from .models import PurchaseOrder
                        try:
                            po = PurchaseOrder.objects.get(pk=po_id)
                            if po.supplier:
                                queryset = queryset.filter(
                                    Q(product_suppliers__supplier=po.supplier) | Q(is_product=False)
                                )
                        except PurchaseOrder.DoesNotExist: pass

        return queryset, use_distinct


    # 🎯 2. ปรับ CSS สำหรับแนวตั้งโดยเฉพาะ (เน้นความคลีน)
    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        return super().render_change_form(request, context, add, change, form_url, obj)

    # ✅ 3. ตัวโชว์ Tag ในหน้ารวมรายการสินค้า (โค้ดเปรมดีอยู่แล้วครับ)
    def display_tags(self, obj):
        tags = obj.tags.all()
        if not tags: return "-"
        html = "".join([
            f'<span style="background:{t.color}; color:white; padding:2px 8px; '
            f'border-radius:12px; margin-right:4px; font-size:11px; font-weight:bold; display:inline-block; margin-bottom:2px;">'
            f'{t.name}</span>' for t in tags
        ])
        return mark_safe(html)
    display_tags.short_description = "แท็ก"

    @admin.display(description='ราคาทุน (ใช้จริง)', ordering='buy_price')
    def get_buy_price_display(self, obj):
        price_str = cost_str(obj.buy_price)
        if obj.cost_source == 'bom':
            return format_html('{} <span style="color:#888;font-size:11px;">(จาก BOM)</span>', price_str)
        return price_str

    # 🛠️ จุดที่แก้เพื่อเลิกล่ม: ดัก Error การจัดรูปแบบตัวเลข
    def get_production_cost(self, obj):
        try:
            count = getattr(obj, 'bom_count', 0)
            avg_cost = getattr(obj, 'production_cost_avg', 0)

            # 🔥 ไม้ตาย: ล้างความเป็น SafeString ออกให้หมดก่อนแปลงเป็น float
            clean_str = str(avg_cost).replace(',', '').strip()
            # ถ้าเป็น HTML มา (มี <span...) ให้ตัดเอาเฉพาะตัวเลข
            if '<' in clean_str:
                import re
                clean_str = re.sub('<[^<]+?>', '', clean_str)
            
            try:
                price_val = float(clean_str)
            except:
                price_val = 0.0

            if count and count > 0:
                # จัดรูปแบบทศนิยมข้างนอก format_html เพื่อความปลอดภัย
                display_num = "{:,.2f}".format(price_val)
                return format_html('<b style="color: #28a745;">{}</b> <span style="color: #666;">({})</span>', display_num, count)
            
            if getattr(obj, 'has_bom', False):
                return mark_safe('<span style="color: #999;">0.00 (0)</span>')
        except Exception as e:
            return f"Err: {str(e)[:20]}"
        return "-"

    get_production_cost.short_description = "ต้นทุนBOMเฉลี่ย"

    def get_latest_barcode(self, obj):
        # ดึงจาก property ที่เราเขียนไว้ใน models
        return obj.latest_barcode
    get_latest_barcode.short_description = "บาร์โค้ด (ล่าสุด)"

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related('created_by').prefetch_related(
            'tags', 'barcodes', 'bom_formulas__ingredients__material'
        ).annotate(
            _total_stock_value=ExpressionWrapper(
                F('stock_quantity') * F('sale_price'),
                output_field=DecimalField()
            )
        )
        return queryset
    # 3. สร้างฟังก์ชันแสดงผล (ใน ProductAdmin)
    @admin.display(description='มูลค่า', ordering='-_total_stock_value')
    def get_total_stock_value(self, obj):
        # ✅ ใช้ int() เพื่อปัดเศษทศนิยมทิ้ง และใช้ :, เพื่อใส่คอมมาคั่นหลักพัน
        value = obj._total_stock_value or 0
        return f"{int(value):,}"

    def fast_column_totals(self, queryset, fields):
        # กล่องสรุปยอด: สต็อกปัจจุบัน/มูลค่า รวมด้วย DB ทีเดียว (ไม่ต้องกดคำนวณ)
        # ค้นหา/กรองที่ join ตารางอื่น (บาร์โค้ด, แท็ก) ทำให้แถวซ้ำ -> รวมจากชุด pk ที่ไม่ซ้ำ
        result = (Product.objects.filter(pk__in=queryset.values('pk')).order_by()
                  .aggregate(stock=Sum('stock_quantity'),
                             value=Sum(F('stock_quantity') * F('sale_price'), output_field=DecimalField())))
        totals = {'stock_quantity': Decimal(result['stock'] or 0),
                  'get_total_stock_value': result['value'] or Decimal(0)}
        return {f: v for f, v in totals.items() if f in fields}

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    COST_SOURCE_LABELS = {'manual': 'กำหนดเอง', 'bom': 'จาก BOM', 'supplier': 'อัตโนมัติจาก Supplier'}

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance

        if not obj.pk:
            return

        # อ่านค่าล่าสุดจาก DB (หลัง inline ทุกตัว save เสร็จแล้ว — เผื่อ signal ของ ProductSupplier คำนวณไปแล้วรอบนึง)
        obj.refresh_from_db()
        changes = obj.recalc_cost_and_price()

        auto_filled = []
        if 'auto_cost' in changes:
            auto_filled.append(f"ต้นทุนอัตโนมัติ = {cost_str(changes['auto_cost'])}")
        if 'buy_price' in changes:
            src = self.COST_SOURCE_LABELS.get(obj.cost_source, 'อัตโนมัติ')
            auto_filled.append(f"ต้นทุนที่ใช้จริง ({src}) = {cost_str(changes['buy_price'])}")
        if 'sale_price' in changes:
            auto_filled.append(f"ราคาขาย = {changes['sale_price']:,.2f}")

        if auto_filled:
            self.message_user(
                request,
                f"คำนวณอัตโนมัติ ({obj.name}): {', '.join(auto_filled)} บาท",
                messages.INFO,
            )

    # ✅ แทนที่หน้า "History" เดิม (ที่โชว์แค่การแก้ไขข้อมูล) ด้วยประวัติแบบเต็ม
    # รวมซื้อเข้า/ขายออก/ผลิต/ยกเลิก เข้าไปด้วย — เรียกจากปุ่ม History เดิมของ Django admin ได้เลย
    def history_view(self, request, object_id, extra_context=None):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบสินค้านี้")

        rows = build_product_history_rows(obj)

        paginator = Paginator(rows, 50)
        page_number = request.GET.get('p') or 1
        page_obj = paginator.get_page(page_number)

        context = {
            **self.admin_site.each_context(request),
            'title': f"ประวัติสินค้า: {obj.name}",
            'object': obj,
            'opts': self.model._meta,
            'page_obj': page_obj,
            'rows': page_obj.object_list,
            'total_count': paginator.count,
        }
        context.update(extra_context or {})
        return TemplateResponse(request, 'admin/product_history.html', context)

    class Media:
        js = ('js/admin_sum_selected.js', 'js/product_barcode_primary_unit.js', 'js/currency_rate.js') # เรียกไฟล์ JS มาใช้งาน

@admin.register(BOM)
class BOMAdmin(DocumentLockMixin, UnfoldModelAdmin):
    list_display = ('name', 'product', 'get_customer', 'total_cost_display', 'unit', 'machine_display', 'production_rate_display', 'created_by')
    # เวลาผลิต: ไม่กรอกเองแล้ว แสดง ผลผลิต/เวลา จาก O4 เครื่องจักร (คิดตอนแสดงผล -> แก้ O4 แล้วขึ้นทันทีไม่ต้อง save สูตร)
    fields = ('product', 'name', 'customer', 'unit', 'machine_display', 'production_rate_display', 'created_by', 'updated_by')
    list_filter = (('product__category', AutocompleteSelectMultipleFilter),
                   ('customer', AutocompleteSelectMultipleFilter))
    list_filter_submit = True
    autocomplete_fields = ['product', 'customer']
    search_fields = ['name', 'product__name', 'product__code', 'product__barcodes__code', 'customer__company_name']

    @admin.display(description="ลูกค้า", ordering='customer__company_name')
    def get_customer(self, obj):
        return obj.customer.company_name if obj.customer_id else "ทุกลูกค้า"
    inlines = [BOMIngredientInline]
    readonly_fields = ('created_by', 'updated_by', 'machine_display', 'production_rate_display')

    def _capacity_summary(self, obj):
        if not obj or not obj.pk:
            return '-', '-'
        cache = getattr(obj, '_capacity_summary_cache', None)
        if cache is None:
            cache = machine_capacity_summary(machine_capacities_for(obj.product_id, bom_barcode(obj)))
            obj._capacity_summary_cache = cache
        return cache

    @admin.display(description="เครื่องจักร")
    def machine_display(self, obj):
        return self._capacity_summary(obj)[0]

    @admin.display(description="เวลาผลิต (ผลผลิต / เวลา)")
    def production_rate_display(self, obj):
        return self._capacity_summary(obj)[1]

    def total_cost_display(self, obj):
        try:
            return f"{float(obj.total_cost):,.2f}"
        except: return "0.00"
    
    def save_model(self, request, obj, form, change):
        if not change: obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "product":
            kwargs["queryset"] = Product.objects.filter(has_bom=True)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    class Media:
        js = ('js/product_barcode_sync.js', 'js/bom_name_barcode_autofill.js')

class PurchaseOrderAdminForm(forms.ModelForm):
    """สกุลเงิน + ExRate ของใบ: บาท = เรท 1 / สกุลอื่นต้องกรอกเรท (ว่างหรือ 1 = ยังไม่ได้กรอก)"""
    class Meta:
        model = PurchaseOrder
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'exchange_rate' in self.fields:
            self.fields['exchange_rate'].required = False
            # บาท = เรท 1 ล็อกตั้งแต่ตอนเปิดหน้า (ไม่รอ JS) — เปลี่ยนสกุลเงินแล้ว js/currency_rate.js ปลด/ล็อกให้
            currency = (self.data.get(self.add_prefix('currency')) if self.is_bound
                        else self.initial.get('currency', getattr(self.instance, 'currency', 'THB'))) or 'THB'
            if currency == 'THB':
                self.fields['exchange_rate'].widget.attrs.update({'readonly': True, 'style': 'background:#f1f5f9;'})

    def clean(self):
        cleaned = super().clean()
        currency = cleaned.get('currency') or 'THB'
        rate = cleaned.get('exchange_rate')
        if currency == 'THB':
            cleaned['exchange_rate'] = Decimal('1')
        elif not rate or rate == 1:
            self.add_error('exchange_rate',
                           f"⚠️ ใบสั่งซื้อสกุล {CURRENCY_LABELS.get(currency, currency)} ต้องกรอก ExRate (บาทต่อ 1 หน่วยเงิน)")
        return cleaned


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(ColumnTotalsMixin, DetailedHistoryMixin, ExportToExcelMixin, DocumentLockMixin, UnfoldModelAdmin):
    list_display = ('po_number', 'supplier', 'order_date', 'status', 'get_diff')
    list_filter = (
        ('status', MultipleChoicesDropdownFilter),
        ('order_date', DjangoDateRangeFilter),
        ('supplier', AutocompleteSelectMultipleFilter),
        ('items__product__tags', PurchaseOrderTagsFilter),
    )
    list_filter_submit = True
    search_fields = ('po_number', 'invoice_no_supplier', 'items__product__name',
    'items__product__barcodes__code', 'supplier__company_name')
    autocomplete_fields = ['supplier']
    form = PurchaseOrderAdminForm
    inlines = [PurchaseItemInline, PurchaseReceiptLogInline]
    date_hierarchy = 'order_date' # ✅ เพิ่มบรรทัดนี้ค่ะ
    # สถานะการเงินคำนวณจากรายการจ่ายเงิน (A3) เท่านั้น — เลือกเองไม่ได้ (กันสถานะไม่ตรงกับยอดที่จ่ายจริง)
    readonly_fields = ('created_by', 'status', 'payment_status')

    actions = ['mark_as_completed', 'force_mark_as_completed', 'export_to_excel']

    def get_fields(self, request, obj=None):
        # สกุลเงิน + ExRate อยู่บรรทัดเดียวกับเลข Invoice ผู้ขาย (ต่อท้าย)
        fields = [f for f in super().get_fields(request, obj) if f not in ('currency', 'exchange_rate')]
        return [('invoice_no_supplier', 'currency', 'exchange_rate') if f == 'invoice_no_supplier' else f
                for f in fields]

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/print/', self.admin_site.admin_view(self.print_view), name='stocks_purchaseorder_print'),
            path('<int:object_id>/print-receipt/', self.admin_site.admin_view(self.print_receipt_view), name='stocks_purchaseorder_print_receipt'),
            path('<int:object_id>/unlock/', self.admin_site.admin_view(self.unlock_view), name='stocks_purchaseorder_unlock'),
        ]
        return custom_urls + super().get_urls()

    def unlock_view(self, request, object_id):
        # 🎯 ทำเป็น view แยกต่างหาก (ไม่ยัดปุ่มเข้าไปใน form ของ change_view) เพราะตอนสถานะ
        # Completed ฟอร์มทั้งหน้าจะถูก render แบบ readonly ล้วนๆ (has_change_permission เป็น False
        # ตอน GET) ไม่มี <input> จริงให้ submit เลย ถ้ายัดปุ่ม submit เข้าไปในฟอร์มนั้นจะโดน Django
        # เช็ค required fields (Customer, VAT ฯลฯ) แล้ว error "This field is required." ทั้งที่ไม่ได้
        # จะแก้ field พวกนั้นเลย — เลี่ยงปัญหานี้โดยไม่ผ่าน form validation ของ change_view เลย
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งซื้อนี้")
        if obj.status == 'Completed':
            obj.status = 'Partially Received'
            obj.save(update_fields=['status'])
            self.message_user(request,
                f"🔓 ปลดล็อคใบสั่งซื้อ {obj.po_number} แล้ว แก้ไขรายการรับของได้ตามปกติ — "
                f"ถ้าแก้เสร็จแล้วยอดรับยังครบเหมือนเดิม ระบบจะปิดงานให้อัตโนมัติ")
        return HttpResponseRedirect(reverse('admin:stocks_purchaseorder_change', args=[obj.pk]))

    def print_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งซื้อนี้")
        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'items': obj.items.all().order_by('id').select_related('product'),
            'title': f"ใบสั่งซื้อ {obj.po_number}",
        }
        return TemplateResponse(request, 'admin/purchase_order_print.html', context)

    def print_receipt_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งซื้อนี้")
        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'receipts': obj.receipt_logs.all().order_by('received_date', 'id').select_related('product'),
            'title': f"ใบรับสินค้า {obj.po_number}",
        }
        return TemplateResponse(request, 'admin/purchase_receipt_print.html', context)

    @staticmethod
    def _po_shortfall(po):
        """จำนวนที่ยัง 'รับไม่ครบ' (ชิ้น) — 0 = รับครบแล้ว"""
        total_ordered = po.items.aggregate(t=Sum('quantity_ordered'))['t'] or 0
        total_received = po.items.aggregate(t=Sum('quantity_received'))['t'] or 0
        return max(0, total_ordered - total_received)

    def _do_complete(self, request, queryset):
        """ปิดงานแบบ per-object เพื่อให้ประวัติเอกสารบันทึกไว้ (bulk .update() ไม่ลง log)"""
        done = 0
        for po in queryset:
            if po.status == 'Completed':
                continue
            po.status = 'Completed'
            if not po.received_date and po.items.aggregate(t=Sum('quantity_received'))['t']:
                po.received_date = datetime.date.today()
            po.save(update_fields=['status', 'received_date'])
            self.log_change(request, po, "ปิดงาน (เปลี่ยนสถานะเป็น Completed)")
            done += 1
        return done

    @admin.action(description="✅ เปลี่ยนสถานะเป็น: เสร็จงาน/ปิดงาน")
    def mark_as_completed(self, request, queryset):
        under = [po for po in queryset if self._po_shortfall(po) > 0]
        ok = queryset.exclude(pk__in=[po.pk for po in under])
        done = self._do_complete(request, ok)
        if done:
            self.message_user(request, f"ปิดงานสำเร็จ {done} รายการแล้วค่ะ")
        if under:
            names = ", ".join(f"{po.po_number} (ขาด {self._po_shortfall(po):,})" for po in under)
            self.message_user(
                request,
                f"⚠️ ไม่ได้ปิด {len(under)} รายการเพราะรับของยังไม่ครบ: {names} — "
                f"ถ้าต้องการปิดทั้งที่รับไม่ครบ ให้ใช้ action “🔒 ปิดงานทั้งที่รับไม่ครบ (บังคับ)”",
                level=messages.WARNING,
            )

    @admin.action(description="🔒 ปิดงานทั้งที่รับไม่ครบ (บังคับ)")
    def force_mark_as_completed(self, request, queryset):
        done = self._do_complete(request, queryset)
        self.message_user(request, f"บังคับปิดงาน {done} รายการแล้ว (รวมที่รับของไม่ครบ)", level=messages.WARNING)

    def response_change(self, request, obj):
        if "_complete_order" in request.POST:
            shortfall = self._po_shortfall(obj)
            if shortfall > 0:
                self.message_user(
                    request,
                    f"⚠️ ยังไม่ได้ปิดงาน — ใบสั่งซื้อนี้รับของยังไม่ครบ (ขาดอีก {shortfall:,} ชิ้น) "
                    f"ถ้าต้องการปิดจริง ๆ ให้กลับไปหน้ารายการ เลือกเอกสารนี้ แล้วใช้ action "
                    f"“🔒 ปิดงานทั้งที่รับไม่ครบ (บังคับ)”",
                    level=messages.WARNING,
                )
                return HttpResponseRedirect(".")
            self._do_complete(request, PurchaseOrder.objects.filter(pk=obj.pk))
            self.message_user(request, f"ปิดงานใบสั่งซื้อ {obj.po_number} เรียบร้อยแล้ว")
            return HttpResponseRedirect(".")
        return super().response_change(request, obj)

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj and change:
            reasons = []
            if obj.status in ('Completed', 'Cancelled'):
                reasons.append(f"สถานะ '{obj.status}'")
            if reasons:
                messages.warning(request,
                    f"🔒 เอกสารนี้ถูกล็อค ({', '.join(reasons)}) — ไม่สามารถเพิ่ม/แก้ไข/ลบรายการรับของได้")
        response = super().render_change_form(request, context, add, change, form_url, obj)
        if obj and change:
            items = PurchaseItem.objects.filter(purchase_order=obj).order_by('id').select_related('product')
            items_data = {}
            for item in items:
                if item.product_id:
                    pid = str(item.product_id)
                    remaining = max(0, item.quantity_ordered - item.quantity_received)
                    if pid not in items_data:
                        items_data[pid] = {'name': str(item.product), 'base_remaining': remaining}
                    else:
                        items_data[pid]['base_remaining'] += remaining
            safe_json = json.dumps({'type': 'receipt', 'form_prefix': 'receipt_logs',
                                    'select_field': 'product', 'qty_field': 'quantity_received',
                                    'items': items_data}).replace('</', '<\\/')
            smart_script = f'<script>window.SMART_INLINE_DATA={safe_json};</script>'
            # ⚠️ ต้องฉีดปุ่ม "เสร็จงาน" เข้า response.content ก่อน </body> โดยตรง (แบบเดียวกับ smart_script
            # ด้านบน) ห้ามฝังผ่าน context['title'] เพราะ Unfold ไม่การันตีว่า {{ title }} จะถูก echo ใน body
            # 🎯 #submit-row ของ Unfold อยู่ "นอก" <form> จริง (เป็น sticky bar แยกต่างหาก) ปุ่ม submit ที่ยัด
            # เข้าไปต้องมี attribute form="{model}_form" กำกับด้วย ไม่งั้นกดแล้วไม่มี <form> ให้ผูก (กดแล้ว
            # ไม่เกิดอะไรขึ้นเลย) — ใช้ได้กับปุ่ม "เสร็จงาน" เพราะตอนนั้นฟอร์มยัง render แบบแก้ไขได้ปกติ
            # แต่ใช้กับปุ่ม "ปลดล็อค" ไม่ได้ เพราะตอนสถานะ Completed ทั้งฟอร์ม render แบบ readonly ล้วนๆ
            # (ไม่มี input จริงให้ Customer/VAT ฯลฯ) submit ทั้งฟอร์มแล้วจะโดน required-field error แทน
            # เลยทำปุ่มปลดล็อคเป็นลิงก์ไปหา view แยกต่างหาก (unlock_view) ที่ไม่ผ่านการ validate ฟอร์มเลย
            form_id = f"{self.model._meta.model_name}_form"
            unlock_url = reverse('admin:stocks_purchaseorder_unlock', args=[obj.pk])
            unlock_btn_html = ''
            if obj.status == 'Completed':
                unlock_btn_html = f'<a href="{unlock_url}" style="display:inline-block; background: #f59e0b; color: white; height: 35px; line-height: 35px; margin-right: 10px; border-radius: 4px; border: none; cursor: pointer; padding: 0 20px; font-weight: bold; text-decoration: none;">🔓 ปลดล็อค (Unlock)</a>'
            complete_btn_script = f"""
                <script>
                    django.jQuery(document).ready(function() {{
                        var target = django.jQuery('#submit-row .flex-col-reverse');
                        if (!target.length) {{ target = django.jQuery('#submit-row'); }}
                        var btn = '<input type="submit" form="{form_id}" value="เสร็จงาน (Complete)" name="_complete_order" style="background: #28a745; color: white; height: 35px; margin-right: 10px; border-radius: 4px; border: none; cursor: pointer; padding: 0 20px; font-weight: bold;">';
                        target.prepend(btn);
                        target.prepend('{unlock_btn_html}');
                    }});
                </script>
            """
            # ปุ่มพิมพ์: แปะเข้าแถบหัวข้อ (h2) ของแต่ละ inline group โดยตรง (โครงสร้างเดียวกับที่ยืนยัน
            # แล้วจาก SalesOrderAdmin) มี fallback ไป submit-row ถ้าหา header ไม่เจอ
            print_po_url = reverse('admin:stocks_purchaseorder_print', args=[obj.pk])
            print_receipt_url = reverse('admin:stocks_purchaseorder_print_receipt', args=[obj.pk])
            print_btn_script = f"""
                <script>
                    django.jQuery(document).ready(function() {{
                        function addPrintBtn(headingText, url, bg, fullLabel) {{
                            var $header = django.jQuery('h2[id$="-heading"]:contains("' + headingText + '")').first();
                            if ($header.length) {{
                                var link = '<a href="' + url + '" target="_blank" class="ml-auto" style="display:inline-block; background:' + bg + '; color:white; height:26px; line-height:26px; border-radius:4px; border:none; cursor:pointer; padding:0 14px; font-weight:bold; font-size:13px; text-decoration:none;">🖨️ พิมพ์</a>';
                                $header.append(link);
                            }} else {{
                                var fallback = django.jQuery('#submit-row .flex-col-reverse');
                                if (!fallback.length) {{ fallback = django.jQuery('#submit-row'); }}
                                var link = '<a href="' + url + '" target="_blank" style="display:inline-block; background:' + bg + '; color:white; height:35px; line-height:35px; margin-right:10px; border-radius:4px; border:none; cursor:pointer; padding:0 20px; font-weight:bold; text-decoration:none;">🖨️ ' + fullLabel + '</a>';
                                fallback.prepend(link);
                            }}
                        }}
                        addPrintBtn('Purchase items', '{print_po_url}', '#17a2b8', 'พิมพ์ใบสั่งซื้อ');
                        addPrintBtn('Purchase receipt logs', '{print_receipt_url}', '#6f42c1', 'พิมพ์ใบรับสินค้า');
                    }});
                </script>
            """
            response.render()
            response.content = response.content.replace(
                b'</body>', (smart_script + complete_btn_script + print_btn_script).encode('utf-8') + b'</body>', 1
            )
        return response

    # ✅ แก้ไขตรงนี้: เพื่อให้บันทึก PurchaseReceiptLog ได้
    # ✅ ปรับโครงสร้างให้เหมือน SalesOrderAdmin เป๊ะๆ
    def save_formset(self, request, form, formset, change):
        if formset.model == PurchaseItem:
            # ส่วนของรายการสินค้า (Items) - ทำเหมือน SO
            instances = formset.save(commit=False)
            for instance in instances:
                instance.save()
            formset.save_m2m()
        else:
            # ✅ ส่วนของประวัติการรับของ (ReceiptLog) 
            # ใช้ท่าเดียวกับ SO คือ formset.save()
            # Django จะจัดการเรื่อง "ลบรายการที่ถูกติ๊ก Delete" ให้เอง 100% ครับ
            formset.save()

    # (ฟังก์ชันอื่นคงเดิมได้เลยค่ะ)
    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        po = form.instance
        product_ids = list(po.items.values_list('product_id', flat=True))
        for warning in po_currency_warnings(po.currency, po.supplier_id, product_ids):
            self.message_user(request, f"⚠️ {po.po_number}: {warning}", messages.WARNING)

    def get_queryset(self, request):
        # .distinct() กัน PO ซ้ำแถวเวลา filter ผ่าน items__product__tags (join หลายชั้น)
        return super().get_queryset(request).select_related('supplier').prefetch_related('items', 'receipt_logs').distinct()

    def get_diff(self, obj):
        ordered = sum(i.quantity_ordered for i in obj.items.all())
        # ใช้ยอดสะสมระดับ PurchaseItem (เป็นชิ้นเสมอ) ไม่ใช่ผลรวมดิบจาก receipt_logs
        # เพราะ receipt_logs.quantity_received อาจกรอกเป็นหน่วยบาร์โค้ด (เช่น แพ็ค)
        received = sum(i.quantity_received for i in obj.items.all())
        return color_diff(received - ordered)

    class Media:
        js = ('js/admin_sum_selected.js', 'js/smart_delivery_inline.js', 'js/purchase_order_supplier_filter.js', 'js/purchase_item_price_autofill.js', 'js/product_barcode_sync.js', 'js/currency_rate.js', 'js/purchase_item_live_total.js')
        css = {'all': ('css/po_currency_row.css',)}

class FactoringDateForm(forms.Form):
    advance_date = forms.DateField(
        label="วันเงินเบิกเข้า", widget=forms.DateInput(attrs=BOX_DATE_ATTRS, format='%Y-%m-%d'),
        help_text="ค่าเริ่มต้น = พรุ่งนี้ (ตรงวันหยุด เสาร์-อาทิตย์/31 ธ.ค./1 ม.ค. เลื่อนเป็นวันทำการถัดไป) กดไอคอนปฏิทินเพื่อเลือกวันเอง")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['advance_date'].initial = next_business_day()


def factoring_confirm(modeladmin, request, pairs, action_name, selected_ids):
    """หน้ายืนยันขายแฟคตอริ่ง (เลือกวันเงินเบิกเข้า) — pairs = [(order, receipt หรือ None)]"""
    # เปลี่ยนวันเงินเบิกเข้าในหน้านี้ -> ส่งฟอร์มกลับมา (ไม่มี apply) เพื่อคำนวณดอกเบี้ยตัวอย่างใหม่ตามวันที่เลือก
    form = FactoringDateForm(request.POST if 'advance_date' in request.POST else None)
    valid = form.is_bound and form.is_valid()
    if 'apply' in request.POST and valid:
        created = 0
        for _order, _receipt, ok, msg in create_factoring_payments_bulk(pairs, form.cleaned_data['advance_date']):
            if ok:
                created += 1
            else:
                modeladmin.message_user(request, msg, messages.WARNING)
        if created:
            modeladmin.message_user(request, f"สร้างรายการรับเงินแฟคตอริ่ง {created} ใบ", messages.SUCCESS)
        return None
    rows = []
    for order, receipt in pairs:
        account = order.customer.receiving_account if order.customer_id else None
        amount = factoring_preview_amount(order, receipt)
        is_fx = account is not None and account.account_type == 'FACTORING'
        advance = round_money(amount * (account.advance_percent or 0) / 100) if is_fx else Decimal(0)
        fee = factoring_fee_amount(amount, account.factoring_fee_percent) if is_fx else Decimal(0)
        # หักดอกเบี้ยทันที: วันเงินเบิกเข้าที่เลือกในฟอร์ม (ยังไม่เลือก = ค่าเริ่มต้น) ถึงวันลูกค้าจ่าย
        interest = Decimal(0)
        if is_fx and account.factoring_interest_timing != 'LATER':
            start = form.cleaned_data['advance_date'] if valid else next_business_day()
            paid = max(factoring_paid_date(order, receipt), start)
            interest, _days = factoring_interest_amount(advance, account.factoring_interest_rate, start, paid)
        rows.append({'doc': receipt.receipt_number if receipt else order.so_number, 'customer': order.customer,
                     'account': account, 'amount': amount, 'advance': advance, 'fee': fee, 'interest': interest,
                     'net': advance - fee - interest})
    # ค่าธรรมเนียมขั้นต่ำต่อลูกหนี้: รวมของลูกค้าเดียวกันไม่ถึงขั้นต่ำ -> เติมส่วนต่างที่ใบสุดท้ายของลูกค้า
    # (ประมาณการ — ถ้าวันเดียวกันมีใบที่ขายไว้ก่อนแล้ว ระบบคิดรวมทั้ง Batch ตอนบันทึก)
    last = {}
    for row in rows:
        if row['account'] is not None and row['account'].account_type == 'FACTORING' and row['amount'] > 0:
            last[(row['account'].pk, row['customer'].pk if row['customer'] else 0)] = row
    for (account_id, customer_id), row in last.items():
        minimum = row['account'].factoring_fee_minimum or Decimal(0)
        same = [r for r in rows if r['account'] is not None and r['account'].pk == account_id
                and (r['customer'].pk if r['customer'] else 0) == customer_id]
        short = round_money(minimum) - sum((r['fee'] for r in same), Decimal(0))
        if minimum and short > 0:
            row['fee'] += short
            row['net'] -= short
    return TemplateResponse(request, 'admin/stocks/factoring_confirm.html', {
        **modeladmin.admin_site.each_context(request),
        'title': "ขายแฟคตอริ่ง", 'opts': modeladmin.model._meta, 'form': form, 'rows': rows,
        'total': sum((r['amount'] for r in rows), Decimal(0)), 'selected_ids': selected_ids,
        'total_advance': sum((r['advance'] for r in rows), Decimal(0)),
        'total_fee': sum((r['fee'] for r in rows), Decimal(0)),
        'total_interest': sum((r['interest'] for r in rows), Decimal(0)),
        'total_net': sum((r['net'] for r in rows), Decimal(0)),
        'action_name': action_name, 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
    })


@admin.action(description="💳 ขายแฟคตอริ่ง (สร้างรายการรับเงิน เบิกล่วงหน้า + ส่วนที่เหลือ)")
def sell_factoring(modeladmin, request, queryset):
    orders = list(queryset.select_related('customer__receiving_account').order_by('so_number'))
    return factoring_confirm(modeladmin, request, [(o, None) for o in orders], 'sell_factoring',
                             [o.pk for o in orders])


@admin.register(SalesOrder)
class SalesOrderAdmin(ColumnTotalsMixin, DetailedHistoryMixin, ExportToExcelMixin, DocumentLockMixin, UnfoldModelAdmin):
    list_display = ('so_number', 'get_po_no_customer', 'customer', 'order_date', 'status', 'vat_percent','get_diff')
    list_filter = (
        ('status', MultipleChoicesDropdownFilter),
        ('order_date', DjangoDateRangeFilter),
        ('customer', AutocompleteSelectMultipleFilter),
        ('items__product__tags', SalesOrderTagsFilter),
    )
    list_filter_submit = True
    search_fields = ('so_number', 'po_no_customer', 'customer__company_name',
        'items__product__barcodes__code', 'receipts__receipt_number')
    autocomplete_fields = ['customer']
    inlines = [SalesItemInline, SalesDeliveryLogInline, SalesPaymentInline]
    readonly_fields = ('created_by', 'status') # ล็อค status ให้ระบบจัดการออโต้
    date_hierarchy = 'order_date' # ✅ เพิ่มบรรทัดนี้ค่ะ
    actions = ['mark_as_completed', sell_factoring, 'export_to_excel']

    @admin.display(description="Customer PO", ordering='po_no_customer')
    def get_po_no_customer(self, obj):
        return obj.po_no_customer or '-'

    def get_queryset(self, request):
        # .distinct() กัน SO ซ้ำแถวเวลา filter ผ่าน items__product__tags (join หลายชั้น)
        return super().get_queryset(request).select_related('customer').prefetch_related('items', 'delivery_logs').distinct()

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/print/', self.admin_site.admin_view(self.print_view), name='stocks_salesorder_print'),
            path('<int:object_id>/print-delivery/', self.admin_site.admin_view(self.print_delivery_view), name='stocks_salesorder_print_delivery'),
            path('<int:object_id>/unlock/', self.admin_site.admin_view(self.unlock_view), name='stocks_salesorder_unlock'),
            path('<int:object_id>/ship/', self.admin_site.admin_view(self.ship_batch_view), name='stocks_salesorder_ship'),
        ]
        return custom_urls + super().get_urls()

    def ship_batch_view(self, request, object_id):
        # 🎯 สร้าง/แก้ไข "รอบส่งของ" ทั้งชุดในคำขอเดียว — ไม่ผ่าน Django formset เลย (นั่นคือต้นตอ
        # บั๊กบันทึกซ้ำเดิม: formset ปฏิบัติกับแถวที่เพิ่มมาแบบ dynamic เป็น "extra form" เสมอ ไม่
        # สนใจค่า -id ที่ส่งมา) ใช้ ORM ธรรมดาสร้าง/แก้ SalesDeliveryLog ทีละแถวผ่าน .save() ปกติ
        # เพื่อให้ side-effect เดิมทำงานครบ (ตัดสต็อก, สะสมยอดใน SalesItem, คำนวณ DC/Rebate/
        # shipment_value ผ่าน sync_dc_rebate_from_contract())
        import datetime as dt_module
        from django.core.exceptions import PermissionDenied
        from django.http import Http404, HttpResponseBadRequest
        from django.utils.dateparse import parse_date
        from django.utils import timezone as tz

        if request.method != 'POST':
            return HttpResponseBadRequest('POST only')
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งขายนี้")

        action = request.POST.get('action', '')

        def _parse_batch_date_only(raw):
            """วันที่ล้วนๆ ไม่มีเวลา — ใช้หา instance เดิม (WHERE) เท่านั้น"""
            raw = (raw or '').strip()
            return parse_date(raw) if raw else None

        def _combine_date_time(date_raw, hour_raw, minute_raw):
            """รวมช่องวันที่ + ชั่วโมง/นาที (เลือกจาก <select> แยก 2 ช่อง ไม่ใช้
            <input type="time"> เพราะโชว์ AM/PM ตาม locale ของเบราว์เซอร์/OS ผู้ใช้ — บังคับ
            24 ชม. เสมอด้วยการเลือกตัวเลขตรงๆ) ไม่กรอกมา default เป็น 10:00 ตามที่เปรมขอ"""
            d = _parse_batch_date_only(date_raw)
            if not d:
                return None
            try:
                h = int(hour_raw)
                assert 0 <= h <= 23
            except (TypeError, ValueError, AssertionError):
                h = 10
            try:
                mi = int(minute_raw)
                assert 0 <= mi <= 59
            except (TypeError, ValueError, AssertionError):
                mi = 0
            t = dt_module.time(h, mi)
            return tz.make_aware(dt_module.datetime.combine(d, t), tz.get_current_timezone())

        if action == 'create_batch':
            ship_date = _combine_date_time(
                request.POST.get('shipped_date'),
                request.POST.get('shipped_hour'),
                request.POST.get('shipped_minute'),
            )
            if not ship_date:
                messages.error(request, "กรุณากรอกวันที่ส่งของก่อน")
                return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

            created_count = 0
            for key, raw_qty in request.POST.items():
                m = re.match(r'^ship_qty_(\d+)$', key)
                if not m:
                    continue
                barcode_id = m.group(1)
                if request.POST.get(f'ship_checked_{barcode_id}') != 'on':
                    continue
                try:
                    qty = int(raw_qty)
                except (TypeError, ValueError):
                    continue
                if qty <= 0:
                    continue
                try:
                    barcode = ProductBarcode.objects.select_related('product').get(pk=barcode_id)
                except ProductBarcode.DoesNotExist:
                    continue
                if not SalesItem.objects.filter(sales_order=obj, barcode_obj=barcode).exists():
                    continue
                log = SalesDeliveryLog(
                    sales_order=obj,
                    barcode_obj=barcode,
                    product=barcode.product,
                    quantity_shipped=qty,
                    shipped_date=ship_date,
                    user=request.user,
                )
                log.save()
                created_count += 1

            if created_count == 0:
                messages.warning(request, "ไม่มีรายการที่ติ๊กไว้ (หรือจำนวนเป็น 0) — ไม่ได้บันทึกอะไรเลย")
                return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

            obj.update_status()
            messages.success(request, f"✅ บันทึกรอบส่งของ {created_count} รายการ วันที่ {ship_date:%d/%m/%Y} แล้ว")

            if request.POST.get('next') == 'print':
                print_url = reverse('admin:stocks_salesorder_print_delivery', args=[obj.pk])
                return HttpResponseRedirect(f"{print_url}?shipped_date={ship_date.isoformat()}")
            return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

        elif action == 'edit_batch_date':
            old_date = _parse_batch_date_only(request.POST.get('old_date'))
            new_date = _combine_date_time(
                request.POST.get('new_date'),
                request.POST.get('new_hour'),
                request.POST.get('new_minute'),
            )
            if not old_date or not new_date:
                messages.error(request, "วันที่ไม่ถูกต้อง")
                return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

            logs = SalesDeliveryLog.objects.filter(sales_order=obj, shipped_date__date=old_date)
            updated_count = 0
            for log in logs:
                log.shipped_date = new_date
                log.save()  # ผ่าน .save() ปกติ ไม่ bulk update — จะได้ recalc DC/Rebate/shipment_value ให้ด้วย
                updated_count += 1

            obj.update_status()
            messages.success(request, f"✅ เปลี่ยนวันที่ส่งของรอบนี้ ({updated_count} รายการ) เป็น {new_date:%d/%m/%Y} แล้ว")

            if request.POST.get('next') == 'print':
                print_url = reverse('admin:stocks_salesorder_print_delivery', args=[obj.pk])
                return HttpResponseRedirect(f"{print_url}?shipped_date={new_date.isoformat()}")
            return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

        return HttpResponseBadRequest('unknown action')

    def unlock_view(self, request, object_id):
        # 🎯 ทำเป็น view แยกต่างหาก (ไม่ยัดปุ่มเข้าไปใน form ของ change_view) เพราะตอนสถานะ
        # Completed ฟอร์มทั้งหน้าจะถูก render แบบ readonly ล้วนๆ (has_change_permission เป็น False
        # ตอน GET) ไม่มี <input> จริงให้ submit เลย ถ้ายัดปุ่ม submit เข้าไปในฟอร์มนั้นจะโดน Django
        # เช็ค required fields (Customer, VAT ฯลฯ) แล้ว error "This field is required." ทั้งที่ไม่ได้
        # จะแก้ field พวกนั้นเลย — เลี่ยงปัญหานี้โดยไม่ผ่าน form validation ของ change_view เลย
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งขายนี้")
        if obj.status == 'Completed':
            obj.status = 'Shipped'
            obj.save(update_fields=['status'])
            self.message_user(request,
                f"🔓 ปลดล็อคใบสั่งขาย {obj.so_number} แล้ว แก้ไขรายการส่งของได้ตามปกติ — "
                f"ถ้าแก้เสร็จแล้วยอดส่งยังครบเหมือนเดิม ระบบจะปิดงานให้อัตโนมัติ")
        return HttpResponseRedirect(reverse('admin:stocks_salesorder_change', args=[obj.pk]))

    def print_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งขายนี้")
        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'items': obj.items.all().order_by('id').select_related('product', 'barcode_obj'),
            'title': f"ใบสั่งขาย {obj.so_number}",
        }
        return TemplateResponse(request, 'admin/sales_order_print.html', context)

    def print_delivery_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        from django.conf import settings
        from .utils import thai_baht_text
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบใบสั่งขายนี้")
        deliveries = (obj.delivery_logs.filter(credit_note_item__isnull=True)
                      .order_by('shipped_date', 'id').select_related('product', 'barcode_obj'))
        # 🎯 กด "พิมพ์" จากรอบใดรอบหนึ่งใน shipment panel (ดู ship_batch_view) จะแนบ shipped_date
        # มาด้วย เพื่อพิมพ์เฉพาะรอบนั้น — ถ้าไม่มี query param นี้ (เช่น เข้าจากปุ่มพิมพ์เดิมที่หัว
        # inline) ยังคง behavior เดิมคือโชว์ประวัติการส่งของทั้งหมด
        shipped_date_param = request.GET.get('shipped_date', '').strip()
        batch_date = None
        if shipped_date_param:
            from django.utils.dateparse import parse_date, parse_datetime
            # รองรับทั้งรูปแบบวันที่ล้วน ("YYYY-MM-DD" จากลิงก์พิมพ์ของแต่ละรอบใน shipment panel)
            # และรูปแบบ datetime เต็ม (จาก ship_batch_view หลังบันทึก/แก้ไขรอบแล้ว redirect มาพิมพ์)
            batch_date = parse_date(shipped_date_param)
            if not batch_date:
                batch_dt = parse_datetime(shipped_date_param)
                batch_date = batch_dt.date() if batch_dt else None
            if batch_date:
                deliveries = deliveries.filter(shipped_date__date=batch_date)
        deliveries = list(deliveries)

        # 🎯 กลุ่มรายการตามบาร์โค้ด — เอกสารนี้เป็นใบส่งของ/ใบกำกับภาษี ต้องโชว์ทีละรายการสินค้า
        # (ไม่ใช่ทีละแถวประวัติการบันทึก) เผื่อกรณีมีหลายแถวของบาร์โค้ดเดียวกันในช่วงที่พิมพ์
        line_map = {}
        line_order = []
        for d in deliveries:
            key = d.barcode_obj_id or f'product-{d.product_id}'
            if key not in line_map:
                unit_name = (d.barcode_obj.unit_name if d.barcode_obj else None) or 'ชิ้น'
                line_map[key] = {
                    'code': d.barcode_obj.code if d.barcode_obj else '-',
                    'product_name': d.product.name if d.product else '-',
                    'unit_name': unit_name,
                    'qty': 0,
                    'value': Decimal('0'),
                }
                line_order.append(key)
            line_map[key]['qty'] += d.quantity_shipped
            line_map[key]['value'] += d.shipment_value

        line_items = []
        for i, key in enumerate(line_order, start=1):
            row = line_map[key]
            unit_price = (row['value'] / row['qty']).quantize(Decimal('0.01')) if row['qty'] else Decimal('0')
            line_items.append({
                'no': i,
                'code': row['code'],
                'product_name': row['product_name'],
                'unit_name': row['unit_name'],
                'qty': row['qty'],
                'unit_price': unit_price,
                'line_total': row['value'],
            })

        subtotal = sum((row['value'] for row in line_map.values()), Decimal('0'))
        vat_percent = obj.vat_percent or Decimal('0')
        vat_amount = (subtotal * vat_percent / Decimal('100')).quantize(Decimal('0.01'))
        grand_total = subtotal + vat_amount

        if batch_date:
            doc_date = batch_date
        elif deliveries:
            doc_date = deliveries[-1].shipped_date.date()
        else:
            doc_date = obj.order_date

        due_date = deliveries[-1].payment_due_date if deliveries else None

        # เลขที่เอกสาร: พิมพ์เจาะจงรอบ -> ใช้เลขที่ใบกำกับภาษี/ใบส่งของ (IV-YYYYMM-####) ตัวเดียว
        # กับใบเสร็จรับเงินของรอบนั้น (SalesReceipt/SalesInvoice = แถวเดียวกัน) ให้ทั้ง 2 จุดพิมพ์
        # โชว์เลขตรงกัน; พิมพ์รวมทุกรอบ (ไม่ระบุ shipped_date) ยัง fallback เป็นเลขใบสั่งขาย
        doc_number = obj.so_number
        if batch_date:
            iv_number = (SalesReceipt.objects
                         .filter(sales_order=obj, shipped_date=batch_date, is_cancelled=False)
                         .values_list('receipt_number', flat=True).first())
            if iv_number:
                doc_number = iv_number

        salesperson = '-'
        if obj.created_by_id:
            salesperson = obj.created_by.get_full_name() or obj.created_by.username

        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'deliveries': deliveries,
            'line_items': line_items,
            'subtotal': subtotal,
            'vat_percent': vat_percent,
            'vat_amount': vat_amount,
            'grand_total': grand_total,
            'amount_words': thai_baht_text(grand_total),
            'doc_number': doc_number,
            'doc_date': doc_date,
            'credit_days': obj.customer.payment_term if obj.customer_id else 0,
            'due_date': due_date,
            'salesperson': salesperson,
            'customer': obj.customer,
            'po_no_customer': obj.po_no_customer,
            'notes': obj.notes,
            'company_name': settings.COMPANY_NAME,
            'company_address': settings.COMPANY_ADDRESS,
            'company_tax_id': settings.COMPANY_TAX_ID,
            'company_phone': settings.COMPANY_PHONE,
            'company_mobile': settings.COMPANY_MOBILE,
            'copies': [
                {'label': 'ต้นฉบับ (เอกสารออกเป็นชุด)', 'page_no': 1},
                {'label': 'สำเนา (เอกสารออกเป็นชุด)', 'page_no': 2},
            ],
            'title': f"ใบส่งสินค้า/ใบกำกับภาษี {doc_number}",
        }
        return TemplateResponse(request, 'admin/sales_delivery_print.html', context)

    @admin.action(description="✅ เปลี่ยนสถานะเป็น: เสร็จงาน/ปิดงาน")
    def mark_as_completed(self, request, queryset):
        queryset.update(status='Completed')
        self.message_user(request, f"ปิดงานสำเร็จ {queryset.count()} รายการแล้วค่ะ")

    def response_change(self, request, obj):
        if "_complete_order" in request.POST:
            obj.status = 'Completed'
            obj.save()
            self.message_user(request, f"ปิดงานใบสั่งขาย {obj.so_number} เรียบร้อยแล้ว")
            return HttpResponseRedirect(".")
        return super().response_change(request, obj)

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj and change:
            reasons = []
            if obj.status in ('Completed', 'Cancelled'):
                reasons.append(f"สถานะ '{obj.status}'")
            if obj.delivery_logs.filter(
                Q(is_revenue_confirmed=True) | Q(is_dc_confirmed=True) | Q(is_rebate_confirmed=True)
            ).exists():
                reasons.append("มีรายการที่ยืนยันใน A5 แล้ว")
            if reasons:
                messages.warning(request,
                    f"🔒 เอกสารนี้ถูกล็อค ({', '.join(reasons)}) — ไม่สามารถเพิ่ม/แก้ไข/ลบรายการส่งของได้")
        response = super().render_change_form(request, context, add, change, form_url, obj)
        if obj and change:
            # Shipment panel: checklist for creating new delivery batches + list of past batches
            # 🎯 group ตาม "วันที่" เท่านั้น (ไม่เอาเวลา) เพราะรายการเก่าก่อนเปลี่ยนมาใช้ checklist
            # (ผ่านระบบ auto-save เดิม) มี shipped_date เป็นเวลาสุ่มไม่ตรงกันเป๊ะ ถ้า group ด้วย
            # datetime ตรงๆ แต่ละแถวเก่าจะกลายเป็นคนละ "รอบ" หมด ยาวรกจนใช้งานไม่ได้
            batch_dates = list(
                SalesDeliveryLog.objects.filter(sales_order=obj, credit_note_item__isnull=True)
                .annotate(_d=TruncDate('shipped_date'))
                .order_by('_d').values_list('_d', flat=True).distinct()
            )
            # เลข IV ของแต่ละรอบ (1 ใบสั่งขาย + 1 วัน = 1 ใบ) โชว์หลังปุ่มพิมพ์
            receipt_numbers = dict(
                SalesReceipt.objects.filter(sales_order=obj, is_cancelled=False)
                .values_list('shipped_date', 'receipt_number')
            )
            batches = [
                {
                    'date': d,
                    'date_iso': d.isoformat(),
                    'receipt_number': receipt_numbers.get(d, ''),
                    # ⏰ default เวลาเป็น 10:00 เสมอ (ตามที่เปรมขอ) — เดิมเก็บแค่วันที่ (group ตาม
                    # วันที่ล้วนๆ กันรายการเก่าที่เวลาสุ่มไม่ตรงกันแตกเป็นคนละรอบ) ตอนแก้ไขย้อนหลัง
                    # เลยต้องมีเวลาให้กรอกด้วยจะได้ตรงกับตอนสร้างรอบใหม่ — ใช้ dropdown ชั่วโมง/นาที
                    # ล้วนๆ (ไม่ใช่ <input type="time"> หรือ "datetime-local") เพราะ input พวกนั้น
                    # โชว์ AM/PM ตาม locale ของเบราว์เซอร์/OS ผู้ใช้ คุมให้เป็น 24 ชม. เสมอไม่ได้
                    'hour': '10',
                    'minute': '00',
                }
                for d in batch_dates
            ]

            # 🎯 order_by('id') = เรียงตามลำดับที่คีย์ในใบสั่งขาย — ไม่ใส่ DB จะคืนลำดับมั่ว (แถวที่ถูก
            # update บ่อยมักไปอยู่ท้าย) และลำดับนี้ไหลต่อไปถึงลำดับ log ส่งของ/ใบส่งสินค้าที่พิมพ์ด้วย
            sales_items = (SalesItem.objects.filter(sales_order=obj)
                           .select_related('barcode_obj', 'product').order_by('id'))
            pending_map = {}
            for item in sales_items:
                if not item.barcode_obj_id:
                    continue
                factor = item.barcode_obj.conversion_factor or 1
                ordered_pieces = item.quantity_ordered or 0
                shipped_units = SalesDeliveryLog.objects.filter(
                    sales_order=obj, barcode_obj=item.barcode_obj, credit_note_item__isnull=True
                ).aggregate(total=Sum('quantity_shipped'))['total'] or 0
                remaining_pieces = ordered_pieces - shipped_units * factor
                remaining = remaining_pieces // factor
                if remaining > 0:
                    key = item.barcode_obj_id
                    if key not in pending_map:
                        pending_map[key] = {
                            'barcode_id': item.barcode_obj_id,
                            'code': item.barcode_obj.code,
                            'product_name': item.product.name if item.product else '-',
                            'unit_name': item.barcode_obj.unit_name or 'ชิ้น',
                            'qty': remaining,
                        }
                    else:
                        pending_map[key]['qty'] += remaining

            shipment_panel_html = render_to_string('admin/sales_shipment_panel.html', {
                'batches': batches,
                # เลข IV ที่ใบถัดไปจะได้ (ยังไม่จองเลข) — เดือนในเลขตามวันที่ส่งของ เลยต้องคิดตามวันที่ที่เลือก:
                # ส่งเลขล่าสุดของแต่ละเดือนไปให้ JS ในหน้า panel คำนวณใหม่ทุกครั้งที่เปลี่ยนวันที่
                'next_receipt_number': generate_number('IV', SalesReceipt, 'receipt_number', timezone.localdate()),
                'iv_last_seq': {
                    row['m']: int(row['last'].split('-')[-1])
                    for row in (SalesReceipt.objects.filter(receipt_number__regex=r'^IV-[0-9]{6}-[0-9]+$')
                                .annotate(m=Substr('receipt_number', 4, 6))
                                .values('m').annotate(last=Max('receipt_number')))
                },
                'pending_items': list(pending_map.values()),
                'next_batch_no': len(batches) + 1,
                'ship_url': reverse('admin:stocks_salesorder_ship', args=[obj.pk]),
                'print_base_url': reverse('admin:stocks_salesorder_print_delivery', args=[obj.pk]),
                # ⏰ default วันที่ส่งของรอบใหม่ = วันนี้ เวลา 10:00 (ตามที่เปรมขอ)
                'default_new_date': timezone.now().date().isoformat(),
                'default_new_hour': '10',
                'default_new_minute': '00',
                'hour_options': [f"{h:02d}" for h in range(24)],
                'minute_options': [f"{m:02d}" for m in range(60)],
            }, request=request)
            shipment_panel_wrapped = f'<div id="sales-shipment-panel-holder" style="display:none;">{shipment_panel_html}</div>'
            move_panel_script = """
                <script>
                    django.jQuery(document).ready(function() {
                        var $holder = django.jQuery('#sales-shipment-panel-holder');
                        var $heading = django.jQuery('h2[id$="-heading"]:contains("Sales delivery logs")').first();
                        var $panel = $holder.children().first();
                        $panel.show();
                        if ($heading.length) {
                            $heading.closest('[id*="delivery_logs"]').before($panel);
                        } else {
                            django.jQuery('#content-main').prepend($panel);
                        }
                        $holder.remove();
                    });
                </script>
            """
            # 🎯 #submit-row ของ Unfold อยู่ "นอก" <form> จริง (เป็น sticky bar แยกต่างหาก) ปุ่ม submit ที่ยัด
            # เข้าไปต้องมี attribute form="{model}_form" กำกับด้วย ไม่งั้นกดแล้วไม่มี <form> ให้ผูก (กดแล้ว
            # ไม่เกิดอะไรขึ้นเลย) — ใช้ได้กับปุ่ม "เสร็จงาน" เพราะตอนนั้นฟอร์มยัง render แบบแก้ไขได้ปกติ
            # แต่ใช้กับปุ่ม "ปลดล็อค" ไม่ได้ เพราะตอนสถานะ Completed ทั้งฟอร์ม render แบบ readonly ล้วนๆ
            # (ไม่มี input จริงให้ Customer/VAT ฯลฯ) submit ทั้งฟอร์มแล้วจะโดน required-field error แทน
            # เลยทำปุ่มปลดล็อคเป็นลิงก์ไปหา view แยกต่างหาก (unlock_view) ที่ไม่ผ่านการ validate ฟอร์มเลย
            form_id = f"{self.model._meta.model_name}_form"
            unlock_url = reverse('admin:stocks_salesorder_unlock', args=[obj.pk])
            unlock_btn_html = ''
            if obj.status == 'Completed':
                unlock_btn_html = f'<a href="{unlock_url}" style="display:inline-block; background: #f59e0b; color: white; height: 35px; line-height: 35px; margin-right: 10px; border-radius: 4px; border: none; cursor: pointer; padding: 0 20px; font-weight: bold; text-decoration: none;">🔓 ปลดล็อค (Unlock)</a>'
            complete_btn_script = f"""
                <script>
                    django.jQuery(document).ready(function() {{
                        var target = django.jQuery('#submit-row .flex-col-reverse');
                        if (!target.length) {{ target = django.jQuery('#submit-row'); }}
                        var btn = '<input type="submit" form="{form_id}" value="เสร็จงาน (Complete)" name="_complete_order" style="background: #218838; color: white; height: 35px; margin-right: 10px; border-radius: 4px; border: none; cursor: pointer; padding: 0 20px; font-weight: bold;">';
                        target.prepend(btn);
                        target.prepend('{unlock_btn_html}');
                    }});
                </script>
            """
            # ปุ่มพิมพ์: แปะเข้าแถบหัวข้อ (h2) ของแต่ละ inline group โดยตรง (ตรวจสอบโครงสร้างจริงของ
            # Unfold แล้วว่า h2 มี id="<formset-prefix>-heading" และข้อความในนั้นคือ verbose_name_plural
            # ล้วนๆ) ถ้าหา header ไม่เจอ (เผื่อ Unfold เปลี่ยนโครงสร้างในอนาคต) ให้ fallback ไป submit-row
            print_so_url = reverse('admin:stocks_salesorder_print', args=[obj.pk])
            print_delivery_url = reverse('admin:stocks_salesorder_print_delivery', args=[obj.pk])
            print_btn_script = f"""
                <script>
                    django.jQuery(document).ready(function() {{
                        function addPrintBtn(headingText, url, bg, fullLabel) {{
                            var $header = django.jQuery('h2[id$="-heading"]:contains("' + headingText + '")').first();
                            if ($header.length) {{
                                var link = '<a href="' + url + '" target="_blank" class="ml-auto" style="display:inline-block; background:' + bg + '; color:white; height:26px; line-height:26px; border-radius:4px; border:none; cursor:pointer; padding:0 14px; font-weight:bold; font-size:13px; text-decoration:none;">🖨️ พิมพ์</a>';
                                $header.append(link);
                            }} else {{
                                var fallback = django.jQuery('#submit-row .flex-col-reverse');
                                if (!fallback.length) {{ fallback = django.jQuery('#submit-row'); }}
                                var link = '<a href="' + url + '" target="_blank" style="display:inline-block; background:' + bg + '; color:white; height:35px; line-height:35px; margin-right:10px; border-radius:4px; border:none; cursor:pointer; padding:0 20px; font-weight:bold; text-decoration:none;">🖨️ ' + fullLabel + '</a>';
                                fallback.prepend(link);
                            }}
                        }}
                        addPrintBtn('Sales items', '{print_so_url}', '#17a2b8', 'พิมพ์ใบสั่งขาย');
                        addPrintBtn('Sales delivery logs', '{print_delivery_url}', '#6f42c1', 'พิมพ์ใบส่งสินค้า');
                    }});
                </script>
            """
            response.render()
            response.content = response.content.replace(
                b'</body>', (shipment_panel_wrapped + move_panel_script + complete_btn_script + print_btn_script).encode('utf-8') + b'</body>', 1
            )
        return response

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def get_diff(self, obj):
        ordered = sum(i.quantity_ordered for i in obj.items.all())
        shipped = sum(l.quantity_shipped for l in obj.delivery_logs.all() if not l.credit_note_item_id)
        return color_diff(shipped - ordered)
    get_diff.short_description = "สถานะส่งของ"

    # ❗ ต้องเพิ่มฟังก์ชันนี้เข้าไปด้วย ระบบถึงจะหาตัวสร้างใบ PD เจอครับ
    def create_auto_production_order(self, sales_item, user):
        from .models import ProductionOrder, BOM
        import datetime
        
        # 1. เช็กสถานะ "สินค้าผลิตเอง" (has_bom)
        if not getattr(sales_item.product, 'has_bom', False):
            return "NOT_MANUFACTURED" # คืนค่าบอกว่าตัวนี้ไม่ใช่สินค้าผลิต

        # สูตรที่ใช้: สูตรเฉพาะลูกค้าของ SO นี้ > สูตรทุกลูกค้า (pick_bom)
        # ใช้สูตรที่ติดมากับบรรทัดตรงๆ เฉพาะเมื่อเป็นสูตรของลูกค้ารายนี้ — ถ้าเป็นสูตรทุกลูกค้า (เช่น ตั้งไว้ก่อนมี
        # สูตรเฉพาะลูกค้า) หรือของลูกค้ารายอื่น ให้เลือกใหม่ตามลูกค้า
        customer_id = sales_item.sales_order.customer_id
        bom_to_use = sales_item.bom
        if not bom_to_use or bom_to_use.customer_id != customer_id:
            bom_to_use = pick_bom(sales_item.product, sales_item.barcode_obj, customer_id) or (
                bom_to_use if bom_to_use and bom_to_use.customer_id is None else None)

        # 2. เช็กว่ามีสูตร BOM ที่ใช้กับลูกค้ารายนี้ได้จริงไหม
        if not bom_to_use:
            return "NO_BOM_FORMULA" # คืนค่าบอกว่ายังไม่ได้ทำสูตร

        # 3. ตรวจสอบจำนวนสั่งซื้อ
        qty = getattr(sales_item, 'quantity_ordered', 0)
        if qty <= 0:
            return "ZERO_QTY"

        # 4. ถ้าผ่านเงื่อนไขทั้งหมด -> สร้างใบผลิต
        try:
            new_pd = ProductionOrder(
                product=sales_item.product,
                bom=bom_to_use,
                quantity_planned=qty,
                status='Draft',
                order_date=datetime.date.today(),
                created_by=user,
                notes=f"Auto PD จาก SO: {sales_item.sales_order.so_number}"
            )
            new_pd.save()
            return new_pd # คืนค่า object PD เมื่อสำเร็จ
        except Exception:
            return "SAVE_ERROR"
    
    @admin.action(description='⚡ เปิดใบสั่งผลิต (Auto PD)')
    def make_production_order(self, request, queryset):
        created_count = 0
        fail_list = []

        for so in queryset:
            for item in so.items.all():
                # เรียกใช้ฟังก์ชัน Engine ที่เราปรับปรุง
                new_pd = self.create_auto_production_order(item, request.user)

                # ฟังก์ชันคืน ProductionOrder เมื่อสำเร็จ / คืนรหัส error เป็นข้อความ (เดิมนับข้อความเป็น "สำเร็จ")
                if not isinstance(new_pd, str):
                    created_count += 1
                elif new_pd == "NO_BOM_FORMULA":
                    fail_list.append(f"{item.product.name} ({so.so_number})")

        # สรุปผลบนแถบแจ้งเตือน
        if created_count > 0:
            self.message_user(request, f"✅ สร้างสำเร็จ {created_count} รายการ", messages.SUCCESS)

        if fail_list:
            msg = "⚠️ ข้ามรายการที่ไม่มีสูตรผลิตสำหรับลูกค้ารายนี้: " + ", ".join(fail_list)
            self.message_user(request, msg, messages.WARNING)
            
    # ✅ ฟังก์ชันสร้างใบผลิตอัตโนมัติ
    def save_formset(self, request, form, formset, change):
        from django.contrib import messages
        from .models import SalesItem

        if formset.model == SalesItem:
            # เราต้องหาว่าอันไหนกำลังจะโดนลบ เพื่อตัดยอดออกจาก Planning
            deleted_count = 0
            for delete_form in formset.deleted_forms:
                if delete_form.instance.pk:
                    deleted_count += 1
            
            # บันทึกข้อมูลลงฐานข้อมูล (รวมถึงสั่งลบรายการที่ติ๊กไว้ด้วย)
            instances = formset.save(commit=False)
            
            # สั่งลบจริงในฐานข้อมูลสำหรับรายการที่ติ๊ก Delete
            for obj in formset.deleted_objects:
                obj.delete()
            
            # ตัวนับแยกประเภท
            count_success = 0
            count_not_manufactured = 0
            count_no_formula = 0
            
            for instance in instances:
                instance.save() # เซฟข้อมูลเบื้องต้นก่อน
                
                # ตรวจสอบ: ถ้าติ๊ก auto_produce และยังไม่ได้ถูกผลิต
                if getattr(instance, 'auto_produce', False) and not getattr(instance, 'is_produced', False):
                    
                    result = self.create_auto_production_order(instance, request.user)
                    
                    if isinstance(result, object) and not isinstance(result, str):
                        # ✅ กรณีสำเร็จ
                        instance.is_produced = True
                        instance.save()
                        count_success += 1
                    else:
                        # ❌ กรณีไม่สำเร็จ: ล้างติ๊กถูกออกทันที
                        instance.auto_produce = False
                        instance.save()
                        
                        # แยกประเภท Error เพื่อเก็บยอดสรุป
                        if result == "NOT_MANUFACTURED":
                            count_not_manufactured += 1
                        elif result == "NO_BOM_FORMULA":
                            count_no_formula += 1

            formset.save_m2m()

            # 📢 สรุปข้อความแจ้งเตือนแยกตามประเภท
            if count_success > 0:
                messages.success(request, f"✅ สร้างใบผลิตสำเร็จ {count_success} รายการ")
            
            if count_not_manufactured > 0:
                messages.warning(request, f"ℹ️ ไม่ใช่สินค้าผลิตเอง {count_not_manufactured} รายการ (ระบบล้างติ๊กออกให้แล้ว)")
            
            if count_no_formula > 0:
                messages.error(request, f"⚠️ ยังไม่ได้สร้างสูตร BOM {count_no_formula} รายการ (กรุณาไปสร้างสูตรก่อน)")
        else:
            formset.save()

    def get_confirmed_status(self, obj):
        # ไปแอบดูใน Log ว่ามีการติ๊กรับชำระเงินหรือยัง
        from .models import SalesDeliveryLog # 👈 Import มาใช้ตรงๆ
        
        # ใช้ obj (ที่เป็น SalesOrder) ไปหาใน Log
        confirmed = SalesDeliveryLog.objects.filter(
            sales_order=obj, 
            is_revenue_confirmed=True
        ).exists()
        
        if confirmed:
            return format_html('<span style="color:green;"><b>✔ ยืนยันยอดจากใบส่งของแล้ว</b></span>')
        return format_html('<span style="color:gray;">รอยืนยันยอด</span>')
        
    get_confirmed_status.short_description = "สถานะการตรวจสอบ"

    def has_change_permission(self, request, obj=None):
        if obj:
            # 🔒 เปลี่ยนจากเช็ก Confirmation เป็นเช็กสถานะใบสั่งขาย
            if obj.status == 'Completed':
                return False # ล็อคเฉพาะตอนกด "เสร็จงาน/ปิดงาน" เท่านั้น — ปุ่ม "ปลดล็อค" ไม่ผ่านเส้นทางนี้
                             # (เป็นลิงก์ไป unlock_view แยกต่างหาก ใช้ has_view_or_change_permission แทน)
        return super().has_change_permission(request, obj)
    class Media:
        # ⚠️ delivery_barcode_select2.js ต้องโหลดก่อน smart_delivery_inline.js เสมอ — ตัวมันดักจับ
        # submit event ของฟอร์มหลักไว้ก่อน (เพื่อรอ auto-save ที่ยังค้างอยู่ให้เสร็จก่อนค่อยปล่อยให้
        # submit จริง) ถ้าโหลดสลับกัน ตัวกันกด submit ซ้ำใน smart_delivery_inline.js จะบล็อคการ
        # re-submit ทีหลังของมันไปด้วย (เพราะ set flag "submitted" ไปแล้วตั้งแต่รอบแรก)
        js = ('js/admin_sum_selected.js', 'js/delivery_barcode_select2.js', 'js/smart_delivery_inline.js', 'js/sales_item_barcode_autofill.js', 'js/product_barcode_sync.js', 'js/sales_item_row_number.js', 'js/sales_item_autocomplete_delay.js', 'js/sales_item_add_count.js', 'js/sales_order_customer_filter.js')


def _receipt_line_items(deliveries):
    """รวม SalesDeliveryLog ของรอบนี้เป็นรายการต่อบาร์โค้ด (เหมือน print_delivery_view)
    deliveries: list ที่ select_related('product', 'barcode_obj') มาแล้ว — ไม่ยิง query เพิ่ม
    คืน (line_items, subtotal)"""
    line_map = {}
    line_order = []
    for d in deliveries:
        key = d.barcode_obj_id or f'product-{d.product_id}'
        if key not in line_map:
            line_map[key] = {
                'code': d.barcode_obj.code if d.barcode_obj else '-',
                'product_name': d.product.name if d.product else '-',
                'unit_name': (d.barcode_obj.unit_name if d.barcode_obj else None) or 'ชิ้น',
                'qty': 0,
                'value': Decimal('0'),
            }
            line_order.append(key)
        line_map[key]['qty'] += d.quantity_shipped
        line_map[key]['value'] += d.shipment_value

    line_items = []
    for i, key in enumerate(line_order, start=1):
        row = line_map[key]
        unit_price = (row['value'] / row['qty']).quantize(Decimal('0.01')) if row['qty'] else Decimal('0')
        line_items.append({
            'no': i,
            'code': row['code'],
            'product_name': row['product_name'],
            'unit_name': row['unit_name'],
            'qty': row['qty'],
            'unit_price': unit_price,
            'line_total': row['value'],
        })
    subtotal = sum((row['value'] for row in line_map.values()), Decimal('0'))
    return line_items, subtotal


_THAI_MONTHS = ['', 'มกราคม', 'กุมภาพันธ์', 'มีนาคม', 'เมษายน', 'พฤษภาคม', 'มิถุนายน',
                'กรกฎาคม', 'สิงหาคม', 'กันยายน', 'ตุลาคม', 'พฤศจิกายน', 'ธันวาคม']


def _tax_report_data(receipts):
    """ข้อมูลรายงานภาษีขาย จากใบกำกับ/ใบเสร็จ (IV) ที่เลือก + ใบลดหนี้ (CN) ในช่วงวันที่เดียวกัน
    คืน dict: header (บรรทัดหัวรายงาน), rows, totals — ใช้ร่วมกันทั้งหน้าพิมพ์และ Excel"""
    import re as _re
    from django.conf import settings
    receipts = list(receipts.select_related('sales_order__customer')
                    .order_by('shipped_date', 'receipt_number'))
    rows = []
    for r in receipts:
        c = r.sales_order.customer
        rows.append({
            'date': r.shipped_date, 'doc_number': r.receipt_number,
            'customer': c.company_name if c else '-', 'tax_id': (c.tax_id if c else '') or '',
            'branch': (c.branch if c else '') or '',
            # ใบที่ยกเลิก (กดปุ่มยกเลิกในหน้าใบ) ยังต้องโชว์เลขในรายงาน แต่ไม่นับยอด
            'cancelled': r.is_cancelled,
            'subtotal': Decimal('0') if r.is_cancelled else r.subtotal,
            'vat': Decimal('0') if r.is_cancelled else r.vat_amount,
            'total': Decimal('0') if r.is_cancelled else r.grand_total,
        })
    dates = [r.shipped_date for r in receipts]
    if dates:
        # ใบลดหนี้: ทั้งเดือนของงวดภาษี (ต้นเดือนแรก - สิ้นเดือนสุดท้าย) ไม่ใช่แค่ช่วงวันที่ของใบกำกับที่เลือก
        import calendar
        first, last = min(dates), max(dates)
        month_end = last.replace(day=calendar.monthrange(last.year, last.month)[1])
        rows.extend(_credit_note_tax_rows(first.replace(day=1), month_end))

    for i, row in enumerate(rows, start=1):
        row['no'] = i
        # หน้าพิมพ์แสดงยอดติดลบ (ใบลดหนี้) เป็นตัวเลขในวงเล็บ
        for k in ('subtotal', 'vat', 'total'):
            row[f'{k}_abs'] = abs(row[k])
    totals = {k: sum((row[k] for row in rows), Decimal('0')) for k in ('subtotal', 'vat', 'total')}

    if dates:
        first, last = min(dates), max(dates)
        period = f"เดือน {_THAI_MONTHS[first.month]} {first.year + 543}"
        if (first.year, first.month) != (last.year, last.month):
            period += f" - เดือน {_THAI_MONTHS[last.month]} {last.year + 543}"
    else:
        period = '-'
    # ชื่อผู้ประกอบการในหัวรายงานไม่ใส่ "(สำนักงานใหญ่)" ต่อท้าย (ตามแบบรายงานที่ใช้ยื่นจริง)
    company = _re.sub(r'\s*\(สำนักงานใหญ่\)\s*$', '', settings.COMPANY_NAME)
    header = [
        'รายงานภาษีขาย',
        f'สำหรับงวดภาษี {period}',
        f'ชื่อผู้ประกอบการ {company} เลขประจำตัวผู้เสียภาษีอากร {settings.COMPANY_TAX_ID}',
        f'ชื่อสถานที่ประกอบการ  {settings.COMPANY_ADDRESS}',
    ]
    return {'header': header, 'rows': rows, 'totals': totals}


def _credit_note_tax_rows(date_from, date_to):
    """ใบลดหนี้ในช่วงวันที่ — ยอดติดลบ (แสดงในวงเล็บ) ต่อท้ายรายงานภาษีขาย"""
    rows = []
    cns = (CreditNote.objects.filter(doc_date__gte=date_from, doc_date__lte=date_to)
           .select_related('sales_order__customer').order_by('doc_date', 'cn_number'))
    for cn in cns:
        c = cn.sales_order.customer
        rows.append({
            'date': cn.doc_date, 'doc_number': cn.cn_number,
            'customer': c.company_name if c else '-', 'tax_id': (c.tax_id if c else '') or '',
            'branch': (c.branch if c else '') or '', 'cancelled': False,
            'subtotal': -cn.subtotal, 'vat': -cn.vat_amount, 'total': -cn.grand_total,
        })
    return rows


TAX_REPORT_COLUMNS = ['ลำดับที่', 'วัน/เดือน/ปี', 'เลขที่เอกสาร', 'ชื่อลูกค้า', 'เลขผู้เสียภาษี',
                      'สำนักงาน', 'มูลค่า', 'ภาษีมูลค่าเพิ่ม', 'รวม']


def tax_report_excel_response(data, filename):
    from openpyxl.styles import Border, Side
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'รายงานภาษีขาย'
    ncol = len(TAX_REPORT_COLUMNS)
    for i, text in enumerate(data['header'], start=1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=ncol)
        cell = ws.cell(row=i, column=1, value=text)
        cell.font = Font(bold=(i <= 2), size=14 if i == 1 else 11)
        cell.alignment = Alignment(horizontal='center')

    thin = Side(style='thin', color='000000')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_row = len(data['header']) + 1
    for col, title in enumerate(TAX_REPORT_COLUMNS, start=1):
        cell = ws.cell(row=head_row, column=col, value=title)
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color='00B0F0', end_color='00B0F0', fill_type='solid')
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = border

    money = '#,##0.00;(#,##0.00)'
    r = head_row
    for row in data['rows']:
        r += 1
        if row['cancelled']:
            amounts = [None, None, 'ยกเลิก']
        else:
            amounts = [row['subtotal'], row['vat'], row['total']]
        values = [row['no'], row['date'].strftime('%d/%m/%Y'), row['doc_number'], row['customer'],
                  row['tax_id'], row['branch'], *amounts]
        for col, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=col, value=v)
            cell.border = border
            if col >= 7 and row['cancelled']:
                cell.font = Font(bold=True, color='FF0000')
                cell.alignment = Alignment(horizontal='center')
            elif col >= 7:
                cell.number_format = money
            elif col in (1, 2, 3, 5):
                cell.alignment = Alignment(horizontal='center')
                if col == 5:
                    cell.number_format = '@'
    r += 1
    for col, key in ((7, 'subtotal'), (8, 'vat'), (9, 'total')):
        cell = ws.cell(row=r, column=col, value=data['totals'][key])
        cell.font = Font(bold=True)
        cell.number_format = money
        cell.border = Border(top=thin, bottom=Side(style='double', color='000000'))

    for col, width in zip('ABCDEFGHI', (8, 12, 16, 48, 16, 16, 16, 16, 16)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = ws.cell(row=head_row + 1, column=1)

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
    wb.save(response)
    return response


class TaxReportActionsMixin:
    """action รายงานภาษีขาย (พิมพ์ / Excel) สำหรับเมนู A1 ใบเสร็จ และ A2 ใบกำกับภาษี/ใบส่งของ
    Export Excel เดิมของ 2 เมนูนี้ก็ใช้โครงสร้างเดียวกับรายงานภาษีขาย"""

    @admin.action(description="🖨️ พิมพ์รายงานภาษีขาย")
    def print_tax_report(self, request, queryset):
        data = _tax_report_data(queryset)
        return TemplateResponse(request, 'admin/sales_tax_report_print.html', {
            **data, 'title': data['header'][0] + ' ' + data['header'][1],
        })

    @admin.action(description="📊 Export เป็น Excel (รายงานภาษีขาย)")
    def export_to_excel(self, request, queryset):
        return tax_report_excel_response(_tax_report_data(queryset), 'sales_tax_report')



class ReceivePaymentForm(forms.Form):
    """A1/A2 action รับเงินตามยอดค้าง: บัญชีที่รับเงินเข้า + วันที่รับ"""
    bank_account = forms.ModelChoiceField(
        label="บัญชีสำหรับลูกค้าที่ไม่ได้ตั้งบัญชีรับโอน", queryset=BankAccount.objects.none(), widget=box_select(320),
        help_text="ลูกค้าที่ตั้ง \"บัญชีรับโอน\" ใน S1 แล้ว เงินเข้าบัญชีนั้นเสมอ "
                  "(บัญชีแฟคตอริ่ง = เข้า 100% แล้วโอนต่อเข้าบัญชีที่ผูก)")
    payment_date = forms.DateField(label="วันที่รับเงิน",
                                   widget=forms.DateInput(attrs=BOX_DATE_ATTRS, format='%Y-%m-%d'))

    def __init__(self, *args, need_fallback=True, **kwargs):
        super().__init__(*args, **kwargs)
        if need_fallback:
            self.fields['bank_account'].queryset = (BankAccount.objects.filter(is_active=True)
                                                    .exclude(account_type='FACTORING').order_by('-is_default', 'name'))
            self.fields['bank_account'].initial = default_bank_account_id()
        else:
            del self.fields['bank_account']
        self.fields['payment_date'].initial = timezone.localdate()


def _read_amount_inputs(request, rows):
    """A1/A2/A3: ยอดที่จะรับ/จ่ายต่อใบ (ช่อง amount_<pk>) — default = r.outstanding, แก้ได้
    ว่าง/0 = ไม่ทำใบนั้น, ติดลบ/เกินยอดค้าง/ทศนิยมเกิน 2 ตำแหน่ง = error ต่อแถว (ไม่ 500)
    ตั้ง r.receive_amount / r.amount_error / r.receive_input แล้วคืนแถวที่ error"""
    errors = []
    for r in rows:
        r.receive_amount, r.amount_error, r.receive_input = r.outstanding, '', None
        if 'apply' not in request.POST or f'amount_{r.pk}' not in request.POST:
            continue  # ไม่มีช่องยอดส่งมาเลย = ยอดค้างเต็ม (ช่องว่าง = ไม่ทำใบนั้น)
        raw = (request.POST.get(f'amount_{r.pk}') or '').replace(',', '').strip()
        r.receive_input = raw
        try:
            value = Decimal(raw) if raw else Decimal(0)
            if not value.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            r.amount_error = "กรอกเป็นตัวเลข"
        else:
            if value < 0:
                r.amount_error = "ติดลบไม่ได้"
            elif value > r.outstanding:
                r.amount_error = f"เกินยอดค้าง {r.outstanding:,.2f}"
            elif value != value.quantize(Decimal('0.01')):
                r.amount_error = "ทศนิยมได้ 2 ตำแหน่ง"
            else:
                r.receive_amount = value
        if r.amount_error:
            errors.append(r)
    return errors


def _receivable_rows(queryset):
    """แยกใบที่เลือกเป็น (รับได้, ข้าม) — ข้าม: ยกเลิก / รับครบแล้ว / ปิดยอด / SO ขายแฟคตอริ่ง (ไม่ทับรายการที่ระบบสร้าง)"""
    receipts = list(queryset.select_related('sales_order__customer__receiving_account__linked_account')
                    .order_by('due_date', 'shipped_date', 'id'))
    states = receipt_payment_states({r.sales_order_id for r in receipts})
    # ขายแฟคตอริ่งแล้ว: ทั้ง SO (แถวไม่ผูกใบ) หรือเฉพาะใบนั้น
    fx_rows = (SalesPayment.objects.filter(order_id__in={r.sales_order_id for r in receipts})
               .exclude(factoring_role='').values_list('order_id', 'receipt_id'))
    factoring_so = {so for so, rid in fx_rows if rid is None}
    factoring_iv = {rid for so, rid in fx_rows if rid}
    ok, skipped = [], []
    labels = dict(RECEIPT_PAY_STATES)
    for r in receipts:
        state = states.get(r.pk)
        if r.is_cancelled or not state:
            skipped.append((r, "ใบถูกยกเลิก"))
        elif r.sales_order_id in factoring_so or r.pk in factoring_iv:
            skipped.append((r, "ขายแฟคตอริ่ง — ระบบสร้างรายการรับเงินให้แล้ว"))
        elif state[0] in ('PAID', 'SETTLED') or state[1] <= 0:
            skipped.append((r, labels[state[0]]))
        else:
            r.outstanding = state[1]
            customer = r.sales_order.customer
            r.target_account = customer.receiving_account if customer and customer.receiving_account_id else None
            ok.append(r)
    return ok, skipped


def receive_payment_flow(model_admin, request, queryset, selected_ids, action_name, extra_skipped=()):
    """A1/A2/A5 รับเงินตามยอดค้าง: queryset = ใบ IV ที่จะรับ, selected_ids = pk ที่ติ๊กในหน้านั้น (ส่งกลับตอนยืนยัน)"""
    ok, skipped = _receivable_rows(queryset)
    skipped = list(extra_skipped) + skipped
    form = ReceivePaymentForm(request.POST if 'apply' in request.POST else None,
                              need_fallback=any(r.target_account is None for r in ok))
    amount_errors = _read_amount_inputs(request, ok)
    if 'apply' in request.POST and form.is_valid() and not amount_errors:
        to_receive = [r for r in ok if r.receive_amount > 0]
        if not to_receive:
            model_admin.message_user(request, "ไม่มีใบที่ต้องรับเงิน", messages.WARNING)
            return None
        fallback, pay_date = form.cleaned_data.get('bank_account'), form.cleaned_data['payment_date']
        # รับหลายใบพร้อมกัน = เงินก้อนเดียว -> สมุดบัญชีลง 1 รายการต่อ (บัญชี, วันที่) กดยอดใน M2 ดูราย IV ได้
        batch_ref = uuid.uuid4().hex[:16] if len(to_receive) > 1 else ''
        with transaction.atomic():
            for r in to_receive:
                # เข้าบัญชีรับโอนของลูกค้าเสมอ (บัญชีแฟคตอริ่ง: signal โอนต่อเข้าบัญชีที่ผูก 100%)
                SalesPayment.objects.create(
                    order=r.sales_order, receipt=r, amount=r.receive_amount, payment_date=pay_date,
                    bank_account=r.target_account or fallback, remark=f"รับชำระ {r.receipt_number}",
                    batch_ref=batch_ref)
        total = sum((r.receive_amount for r in to_receive), Decimal(0))
        msg = f"บันทึกรับเงิน {len(to_receive)} ใบ รวม {total:,.2f} บาท"
        not_received = len(skipped) + len(ok) - len(to_receive)
        if not_received:
            msg += f" (ข้าม {not_received} ใบ)"
        model_admin.message_user(request, msg, messages.SUCCESS)
        return None
    return TemplateResponse(request, 'admin/stocks/salesreceipt/receive_payment.html', {
        **model_admin.admin_site.each_context(request),
        'title': "รับเงินตามยอดค้าง", 'opts': model_admin.model._meta, 'form': form,
        'rows': ok, 'skipped': skipped, 'amount_errors': amount_errors,
        'total_outstanding': sum((r.outstanding for r in ok), Decimal(0)),
        'total': sum((r.receive_amount for r in ok if not r.amount_error), Decimal(0)),
        'selected_ids': selected_ids,
        'action_name': action_name, 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
    })


class ReceiptPayStateFilter(CheckboxFilter):
    """A1/A2: สถานะรับเงินต่อใบ IV (ยังไม่ถึงกำหนด/ครบกำหนด/เกินกำหนด/รับบางส่วน/รับเงินแล้ว)
    คำนวณใน Python (ไล่ตัดยอดรับเงินของ SO เข้าใบที่ครบกำหนดเก่าสุดก่อน) จึงกรองด้วย pk__in"""
    title = "สถานะรับเงิน"
    parameter_name = 'pay_state'

    def lookups(self, request, model_admin):
        return RECEIPT_PAY_STATES

    def queryset(self, request, queryset):
        wanted = set(self.value() or [])
        if not wanted:
            return queryset
        so_ids = queryset.values_list('sales_order_id', flat=True).distinct()
        ids = [rid for rid, (state, left, owed, due) in receipt_payment_states(so_ids).items()
               if state in wanted or ('PARTIAL' in wanted and 0 < left < owed)]
        return queryset.filter(pk__in=ids)


@admin.register(SalesReceipt)
class SalesReceiptAdmin(ColumnTotalsMixin, TaxReportActionsMixin, UnfoldModelAdmin):
    # 🎯 หน้านี้เป็น "ทะเบียนใบเสร็จ" — สร้าง/ลบเองไม่ได้ ระบบทำอัตโนมัติหลังส่งของ
    #    ผู้ใช้แก้ได้เฉพาะ "วันครบกำหนด" กับ "หมายเหตุ"
    list_display = ('get_shipped_date', 'receipt_number', 'get_customer', 'get_due_date',
                    'get_grand_total', 'get_outstanding', 'get_payment_status', 'print_button')
    list_filter = (
        ('shipped_date', DjangoDateRangeFilter),
        ('due_date', DjangoDateRangeFilter),
        'is_cancelled',
        ('sales_order__customer', AutocompleteSelectMultipleFilter),
        ReceiptPayStateFilter,  # ไว้ท้ายสุด — คำนวณเฉพาะ SO ที่ผ่านตัวกรองอื่นแล้ว
    )
    list_filter_submit = True
    date_hierarchy = 'shipped_date'
    # ค้นได้จาก: เลขที่ใบเสร็จ / เลขใบสั่งขาย (= เลขใบส่งสินค้าในระบบเรา) / เลข PO ลูกค้า / ชื่อลูกค้า
    # (รายการสินค้า + บาร์โค้ด + เลขใบขนส่ง เพิ่มแบบเจาะจงรอบใน get_search_results)
    search_fields = ('receipt_number', 'sales_order__so_number', 'sales_order__po_no_customer',
                     'sales_order__customer__company_name')
    ordering = ('-shipped_date', '-id')
    actions = ['receive_payment', 'sell_factoring_by_receipt', 'print_tax_report', 'export_to_excel']
    # ปุ่ม "ยกเลิก" ล่างขวาในหน้าใบ — ค้างเลขเดิมไว้ (ต่างจากแก้วันส่งของ/ลบรอบใน SO ที่ระบบลบใบทิ้งให้เลขว่าง)
    actions_submit_line = ['cancel_document']
    fields = ('receipt_number', 'get_sales_order_link', 'shipped_date', 'due_date',
              'subtotal', 'vat_amount', 'grand_total', 'notes', 'get_items_preview',
              'created_at', 'updated_at')
    readonly_fields = ('receipt_number', 'get_sales_order_link', 'shipped_date', 'subtotal',
                       'vat_amount', 'grand_total', 'get_items_preview', 'created_at', 'updated_at')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        # ห้ามลบ "จากหน้าใบเสร็จเอง" เท่านั้น (เหมือน M2) — ถ้าห้ามทุกที่ Django จะนับเป็น perms_needed
        # ตอนลบเอกสารต้นทาง (ลูกค้า/SO ที่ลบใบเสร็จตาม CASCADE) แล้วตอบ 403
        url_name = getattr(getattr(request, 'resolver_match', None), 'url_name', '') or ''
        if url_name.startswith('stocks_salesreceipt_'):
            return False
        return super().has_delete_permission(request, obj)

    def get_actions_submit_line(self, request, object_id):
        # ใบที่ยกเลิกไปแล้ว ไม่ต้องโชว์ปุ่มยกเลิก
        if object_id and SalesReceipt.objects.filter(pk=object_id, is_cancelled=True).exists():
            return []
        return super().get_actions_submit_line(request, object_id)

    @unfold_action(description="ยกเลิกใบนี้ (ค้างเลขเดิม)", permissions=['change'], attrs={
        'onclick': "return confirm('ยกเลิกใบนี้? เลขที่เดิมจะค้างไว้ในสถานะยกเลิก (ใช้ซ้ำไม่ได้)\\n"
                   "ใบเสร็จรับเงินกับใบกำกับภาษี/ใบส่งของเป็นเลขเดียวกัน จะถูกยกเลิกทั้งคู่\\n"
                   "ถ้ารอบส่งของยังอยู่ ระบบจะออกใบใหม่ (เลขใหม่) ให้ทันที')",
        'style': 'color:#dc2626;border-color:#dc2626;',
    })
    def cancel_document(self, request, obj):
        old_no = obj.receipt_number
        new = obj.cancel()
        if new is not None:
            self.message_user(request, f"ยกเลิก {old_no} แล้ว — ออกใบใหม่ให้รอบส่งของนี้เป็น {new.receipt_number}",
                              messages.WARNING)
        else:
            self.message_user(request, f"ยกเลิก {old_no} แล้ว", messages.WARNING)

    def get_queryset(self, request):
        # หน้า list: select_related ครบ ไม่มี aggregate ต่อแถว (ยอดเงิน cache ในแถวแล้ว) => query คงที่
        return super().get_queryset(request).select_related(
            'sales_order', 'sales_order__customer', 'sales_order__created_by')

    def get_search_results(self, request, queryset, search_term):
        queryset, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        if request.GET.get('model_name') == 'creditnote':
            # ช่องเลือกใบกำกับในใบลดหนี้ (A9) — ไม่ให้เลือกใบที่ยกเลิกแล้ว
            return queryset.filter(is_cancelled=False), may_have_duplicates
        term = (search_term or '').strip()
        if term:
            from django.db.models import Exists, OuterRef
            # จับเฉพาะ delivery log ที่อยู่ "รอบเดียวกับใบเสร็จ" (SO + วันที่ตรงกัน)
            # -> ค้นชื่อสินค้า / บาร์โค้ด / เลขใบขนส่ง(MB Invoice) ในใบเสร็จได้ตรงจริง ไม่ปนรอบอื่น
            batch_logs = SalesDeliveryLog.objects.filter(credit_note_item__isnull=True).annotate(
                _bd=TruncDate('shipped_date')
            ).filter(
                sales_order_id=OuterRef('sales_order_id'),
                _bd=OuterRef('shipped_date'),
            ).filter(
                Q(product__name__icontains=term)
                | Q(barcode_obj__code__icontains=term)
                | Q(shipping_no__icontains=term)
            )
            queryset = queryset | self.get_queryset(request).filter(Exists(batch_logs))
            may_have_duplicates = True
        return queryset, may_have_duplicates

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/print/', self.admin_site.admin_view(self.print_view),
                 name='stocks_salesreceipt_print'),
        ]
        return custom_urls + super().get_urls()

    @admin.display(description="ลูกค้า", ordering='sales_order__customer__company_name')
    def get_customer(self, obj):
        c = obj.sales_order.customer
        return c.company_name if c else '-'

    @admin.display(description="วันที่", ordering='shipped_date')
    def get_shipped_date(self, obj):
        return obj.shipped_date.strftime('%d/%m/%Y') if obj.shipped_date else '-'

    @admin.display(description="วันครบกำหนด", ordering='due_date')
    def get_due_date(self, obj):
        return obj.due_date.strftime('%d/%m/%Y') if obj.due_date else '-'

    @admin.display(description="ยอดรวมสุทธิ", ordering='grand_total')
    def get_grand_total(self, obj):
        return format_html('<b>{}</b>', f"{obj.grand_total:,.2f}")

    def get_changelist_instance(self, request):
        # คำนวณสถานะรับเงินของทั้งหน้าทีเดียว (query คงที่) แล้วแปะไว้ที่ object ให้ get_payment_status ใช้
        cl = super().get_changelist_instance(request)
        states = receipt_payment_states({r.sales_order_id for r in cl.result_list})
        credited = set(CreditNote.objects.filter(receipt__in=cl.result_list).values_list('receipt_id', flat=True))
        for r in cl.result_list:
            r._pay_state = states.get(r.pk)
            r._has_cn = r.pk in credited
        return cl

    def _state_of(self, obj):
        if not hasattr(obj, '_pay_state'):
            obj._pay_state = receipt_payment_states([obj.sales_order_id]).get(obj.pk)
        return obj._pay_state

    def fast_column_totals(self, queryset, fields):
        # กล่องสรุปยอด: ยอดรวมสุทธิ = DB aggregate, ค้างรับ = คำนวณสถานะทุก SO ตามตัวกรองทีเดียว (ไม่ยิงทีละแถว)
        totals = {}
        if 'get_grand_total' in fields:
            totals['get_grand_total'] = queryset.aggregate(t=Sum('grand_total'))['t'] or 0
        if 'get_outstanding' in fields:
            rows = list(queryset.values_list('pk', 'sales_order_id').distinct())
            states = receipt_payment_states({so for _, so in rows})
            totals['get_outstanding'] = sum((states[pk][1] for pk, _ in rows if pk in states), Decimal(0))
        return totals

    @admin.display(description="ค้างรับ")
    def get_outstanding(self, obj):
        if obj.is_cancelled:
            return '-'
        state = self._state_of(obj)
        if not state:
            return '-'
        # ค้างรับหักใบลดหนี้ที่ผูกใบนี้แล้ว -> ติด flag ให้รู้ว่าทำไมไม่เท่ายอดรวมสุทธิ
        has_cn = getattr(obj, '_has_cn', None)
        if has_cn is None:
            has_cn = obj.credit_notes.exists()
        if not has_cn:
            return f"{state[1]:,.2f}"
        # flag วางมุมขวาบนเหนือตัวเลข ไม่ให้คอลัมน์กว้างขึ้น
        return format_html(
            '<div style="text-align:right; line-height:1; margin-bottom:2px;">'
            '<span style="display:inline-block; background:#ffc107; color:#000; font-size:10px; font-weight:bold; '
            'line-height:14px; padding:0 5px; border-radius:8px;">ลดหนี้</span></div>{}',
            f"{state[1]:,.2f}")

    @admin.action(description="💰 รับเงินตามยอดค้าง (เลือกบัญชีที่รับ)")
    def receive_payment(self, request, queryset):
        return receive_payment_flow(self, request, queryset, list(queryset.values_list('pk', flat=True)),
                                    'receive_payment')

    @admin.action(description="💳 ขายแฟคตอริ่ง (เฉพาะใบที่เลือก)")
    def sell_factoring_by_receipt(self, request, queryset):
        # ขายเฉพาะยอดค้างของใบ IV ที่เลือก (ไม่ใช่ทั้ง SO) — แถวรับเงินผูกใบ + เลข IV ในหมายเหตุ
        receipts = list(queryset.select_related('sales_order__customer__receiving_account').order_by('due_date', 'id'))
        return factoring_confirm(self, request, [(r.sales_order, r) for r in receipts],
                                 'sell_factoring_by_receipt', [r.pk for r in receipts])

    @admin.display(description="สถานะรับเงิน", ordering='due_date')
    def get_payment_status(self, obj):
        if obj.is_cancelled:
            return mark_safe('<b style="color:#dc2626;">ยกเลิก</b>')
        self._state_of(obj)
        if not obj._pay_state:
            return '-'
        state, left, owed, due = obj._pay_state
        labels = dict(RECEIPT_PAY_STATES)
        if state in ('PAID', 'SETTLED'):
            return labels[state]
        if state == 'FACTORED':
            return format_html('<b style="color:#2563eb;">{}</b>', labels[state])
        days =(due - timezone.localdate()).days if due else None
        if state == 'NOT_DUE':
            text = labels[state] + (f" (อีก {days} วัน)" if days is not None else "")
        elif state == 'OVERDUE':
            text = f"🔴 เกินกำหนด {-days} วัน"
        else:
            text = labels[state]
        partial = f" · รับบางส่วน ค้าง {left:,.2f}" if left < owed else ""
        color = {'OVERDUE': '#dc2626', 'DUE_TODAY': '#d97706'}.get(state)
        if color:
            return format_html('<b style="color:{};">{}{}</b>', color, text, partial)
        return text + partial

    @admin.display(description="ใบสั่งขายอ้างอิง")
    def get_sales_order_link(self, obj):
        if not obj.sales_order_id:
            return '-'
        url = reverse('admin:stocks_salesorder_change', args=[obj.sales_order_id])
        return format_html('<a href="{}" target="_blank">{}</a>', url, obj.sales_order.so_number)

    @admin.display(description="พิมพ์")
    def print_button(self, obj):
        if obj.is_cancelled:
            return mark_safe('<span style="color:#dc2626;font-weight:bold;">ยกเลิก</span>')
        url = reverse('admin:stocks_salesreceipt_print', args=[obj.pk])
        return format_html(
            '<a href="{}" target="_blank" style="display:inline-block; background:#6f42c1; '
            'color:#fff; padding:4px 14px; border-radius:4px; font-weight:bold; '
            'text-decoration:none; white-space:nowrap;">🖨️ พิมพ์</a>', url)

    @admin.display(description="รายการสินค้าในใบเสร็จ")
    def get_items_preview(self, obj):
        deliveries = list(
            obj.sales_order.delivery_logs.filter(credit_note_item__isnull=True)
            .annotate(_d=TruncDate('shipped_date')).filter(_d=obj.shipped_date)
            .order_by('shipped_date', 'id').select_related('product', 'barcode_obj')
        )
        line_items, subtotal = _receipt_line_items(deliveries)
        rows = format_html_join(
            '', '<tr><td style="padding:4px 8px;">{}</td><td style="padding:4px 8px;">{}<br>'
            '<span style="color:#888;font-size:11px;">{}</span></td>'
            '<td style="padding:4px 8px;text-align:right;">{} {}</td>'
            '<td style="padding:4px 8px;text-align:right;">{}</td>'
            '<td style="padding:4px 8px;text-align:right;">{}</td></tr>',
            ((it['no'], it['product_name'], it['code'], it['qty'], it['unit_name'],
              f"{it['unit_price']:,.2f}", f"{it['line_total']:,.2f}") for it in line_items)
        )
        return format_html(
            '<table style="border-collapse:collapse;width:100%;font-size:12px;">'
            '<thead><tr style="border-bottom:1px solid #ccc;text-align:left;">'
            '<th style="padding:4px 8px;">#</th><th style="padding:4px 8px;">รายละเอียด</th>'
            '<th style="padding:4px 8px;text-align:right;">จำนวน</th>'
            '<th style="padding:4px 8px;text-align:right;">ราคา/หน่วย</th>'
            '<th style="padding:4px 8px;text-align:right;">ยอดรวม</th></tr></thead>'
            '<tbody>{}</tbody></table>', rows)

    def print_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        from django.conf import settings
        from .utils import thai_baht_text
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = (SalesReceipt.objects
               .select_related('sales_order', 'sales_order__customer', 'sales_order__created_by')
               .filter(pk=object_id).first())
        if obj is None:
            raise Http404("ไม่พบใบเสร็จรับเงินนี้")
        so = obj.sales_order
        deliveries = list(
            so.delivery_logs.filter(credit_note_item__isnull=True)
            .annotate(_d=TruncDate('shipped_date')).filter(_d=obj.shipped_date)
            .order_by('shipped_date', 'id').select_related('product', 'barcode_obj')
        )
        line_items, subtotal = _receipt_line_items(deliveries)
        vat_percent = so.vat_percent or Decimal('0')
        vat_amount = (subtotal * vat_percent / Decimal('100')).quantize(Decimal('0.01'))
        grand_total = subtotal + vat_amount

        salesperson = '-'
        if so.created_by_id:
            salesperson = so.created_by.get_full_name() or so.created_by.username

        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'so': so,
            'line_items': line_items,
            'subtotal': subtotal,
            'vat_percent': vat_percent,
            'vat_amount': vat_amount,
            'grand_total': grand_total,
            'amount_words': thai_baht_text(grand_total),
            'doc_number': obj.receipt_number,
            'doc_date': obj.shipped_date,
            'credit_days': so.customer.payment_term if so.customer_id else 0,
            'due_date': obj.due_date,
            'salesperson': salesperson,
            'customer': so.customer,
            'po_no_customer': so.po_no_customer,
            'notes': obj.notes,
            'company_name': settings.COMPANY_NAME,
            'company_address': settings.COMPANY_ADDRESS,
            'company_tax_id': settings.COMPANY_TAX_ID,
            'company_phone': settings.COMPANY_PHONE,
            'company_mobile': settings.COMPANY_MOBILE,
            'copies': [
                {'label': 'ต้นฉบับ', 'page_no': 1},
                {'label': 'สำเนา', 'page_no': 2},
            ],
            'title': f"ใบเสร็จรับเงิน {obj.receipt_number}",
        }
        return TemplateResponse(request, 'admin/sales_receipt_print.html', context)

    class Media:
        js = ('js/admin_sum_selected.js',)


@admin.register(SalesInvoice)
class SalesInvoiceAdmin(SalesReceiptAdmin):
    # 🎯 เมนู "ใบกำกับภาษี/ใบส่งของ" — แถว/เลขที่เดียวกับ B7 ใบเสร็จรับเงิน (proxy model)
    #    ต่างกันแค่หน้าพิมพ์ (ใช้เลย์เอาต์ใบส่งของ/ใบกำกับภาษี แทนใบเสร็จรับเงิน)
    list_display = ('get_shipped_date', 'get_doc_number', 'get_customer', 'get_due_date',
                    'get_grand_total', 'get_outstanding', 'get_payment_status', 'print_button')
    fields = ('get_doc_number', 'get_sales_order_link', 'shipped_date', 'due_date',
              'subtotal', 'vat_amount', 'grand_total', 'notes', 'get_items_preview',
              'created_at', 'updated_at')
    readonly_fields = ('get_doc_number', 'get_sales_order_link', 'shipped_date', 'subtotal',
                       'vat_amount', 'grand_total', 'get_items_preview', 'created_at', 'updated_at')

    @admin.display(description="เลขที่", ordering='receipt_number')
    def get_doc_number(self, obj):
        return obj.receipt_number

    def get_urls(self):
        # ข้าม SalesReceiptAdmin.get_urls (มันตั้งชื่อ url เป็น stocks_salesreceipt_print ตายตัว)
        # ไปเรียก ColumnTotalsMixin (url column-totals ตั้งชื่อตาม model เอง) -> base แล้วผูกชื่อ url ของเมนูนี้เอง
        custom_urls = [
            path('<int:object_id>/print/', self.admin_site.admin_view(self.print_view),
                 name='stocks_salesinvoice_print'),
        ]
        return custom_urls + ColumnTotalsMixin.get_urls(self)

    @admin.display(description="พิมพ์")
    def print_button(self, obj):
        if obj.is_cancelled:
            return mark_safe('<span style="color:#dc2626;font-weight:bold;">ยกเลิก</span>')
        url = reverse('admin:stocks_salesinvoice_print', args=[obj.pk])
        return format_html(
            '<a href="{}" target="_blank" style="display:inline-block; background:#6f42c1; '
            'color:#fff; padding:4px 14px; border-radius:4px; font-weight:bold; '
            'text-decoration:none; white-space:nowrap;">🖨️ พิมพ์</a>', url)

    def print_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        from django.conf import settings
        from .utils import thai_baht_text
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = (SalesReceipt.objects
               .select_related('sales_order', 'sales_order__customer', 'sales_order__created_by')
               .filter(pk=object_id).first())
        if obj is None:
            raise Http404("ไม่พบใบกำกับภาษี/ใบส่งของนี้")
        so = obj.sales_order
        deliveries = list(
            so.delivery_logs.filter(credit_note_item__isnull=True)
            .annotate(_d=TruncDate('shipped_date')).filter(_d=obj.shipped_date)
            .order_by('shipped_date', 'id').select_related('product', 'barcode_obj')
        )
        line_items, subtotal = _receipt_line_items(deliveries)
        vat_percent = so.vat_percent or Decimal('0')
        vat_amount = (subtotal * vat_percent / Decimal('100')).quantize(Decimal('0.01'))
        grand_total = subtotal + vat_amount

        salesperson = '-'
        if so.created_by_id:
            salesperson = so.created_by.get_full_name() or so.created_by.username

        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'deliveries': deliveries,
            'line_items': line_items,
            'subtotal': subtotal,
            'vat_percent': vat_percent,
            'vat_amount': vat_amount,
            'grand_total': grand_total,
            'amount_words': thai_baht_text(grand_total),
            'doc_number': obj.receipt_number,
            'doc_date': obj.shipped_date,
            'credit_days': so.customer.payment_term if so.customer_id else 0,
            'due_date': obj.due_date,
            'salesperson': salesperson,
            'customer': so.customer,
            'po_no_customer': so.po_no_customer,
            'notes': obj.notes,
            'company_name': settings.COMPANY_NAME,
            'company_address': settings.COMPANY_ADDRESS,
            'company_tax_id': settings.COMPANY_TAX_ID,
            'company_phone': settings.COMPANY_PHONE,
            'company_mobile': settings.COMPANY_MOBILE,
            'copies': [
                {'label': 'ต้นฉบับ (เอกสารออกเป็นชุด)', 'page_no': 1},
                {'label': 'สำเนา (เอกสารออกเป็นชุด)', 'page_no': 2},
            ],
            'title': f"ใบกำกับภาษี/ใบส่งของ {obj.receipt_number}",
        }
        return TemplateResponse(request, 'admin/sales_delivery_print.html', context)


class ProductionMaterialUsageInline(UnfoldTabularInline):
    model = ProductionMaterialUsage
    extra = 0
    fields = ['raw_material', 'get_projected_stock', 'planned_qty', 'actual_qty_to_use', 'used_so_far', 'auto_produce']
    readonly_fields = ['planned_qty', 'used_so_far', 'get_projected_stock'] # สองฟิลด์นี้ให้ระบบคำนวณเอง
    verbose_name = "ส่วนประกอบ/Package ตามสูตร"

    # ใช้สูตรเดียวกับ StockPlanningAdmin.get_available ("คาดการณ์ (Plan)")
    _ACTIVE_PO = ['Draft', 'Pending', 'Confirmed', 'Ordered', 'Paid', 'Loaded', 'Departed', 'Arrived', 'Received', 'Partially Received']
    _ACTIVE_SO = ['Draft', 'Confirmed', 'Shipped']
    _ACTIVE_PD = ['Draft', 'Started', 'Finished']

    def get_projected_stock(self, obj):
        if not obj or not obj.raw_material_id:
            return "-"
        material = obj.raw_material
        p_in = PurchaseItem.objects.filter(
            product=material, purchase_order__status__in=self._ACTIVE_PO
        ).aggregate(t=Sum(Greatest(F('quantity_ordered') - F('quantity_received'), Value(0))))['t'] or 0
        p_out = SalesItem.objects.filter(
            product=material, sales_order__status__in=self._ACTIVE_SO
        ).aggregate(t=Sum(Greatest(F('quantity_ordered') - F('quantity_shipped'), Value(0))))['t'] or 0
        p_receipt = ProductionOrder.objects.filter(
            product=material, status__in=self._ACTIVE_PD
        ).aggregate(t=Sum(Greatest(F('quantity_planned') - F('quantity_actual'), Value(0))))['t'] or 0
        # actual_qty_to_use/used_so_far เป็น DecimalField ต้องระบุ output_field ให้ Value(0) ชัดเจน
        # ไม่งั้น Django จะ error "mixed types: DecimalField, IntegerField"
        # ไม่นับรวมยอดจองของ "ใบสั่งผลิตนี้เอง" เพื่อให้เห็นสต็อกที่มีจริงก่อนหักของใบนี้
        p_usage_qs = ProductionMaterialUsage.objects.filter(
            raw_material=material, production_order__status__in=self._ACTIVE_PD
        )
        if obj.production_order_id:
            p_usage_qs = p_usage_qs.exclude(production_order_id=obj.production_order_id)
        p_usage = p_usage_qs.aggregate(t=Sum(Greatest(F('actual_qty_to_use') - F('used_so_far'), Value(0, output_field=DecimalField()))))['t'] or 0
        net = material.stock_quantity + int(p_in) - int(p_out) + (int(p_receipt) - int(p_usage))
        color = "#dc3545" if net < 0 else "#0d6efd"
        return format_html('<b style="color: {};">{}</b> {}', color, net, material.unit)
    get_projected_stock.short_description = "ยอดสต็อกคาดการณ์"

@admin.register(ProductionOrder)
class ProductionOrderAdmin(ColumnTotalsMixin, DocumentLockMixin, UnfoldModelAdmin):
    fields = ['product', 'barcode_obj', 'machine_display', 'bom', 'quantity_planned', 'quantity_actual', 'created_by','status', 'notes']
    list_display = ('pd_number', 'product', 'quantity_planned', 'quantity_actual', 'get_diff', 'status')
    list_filter = (
        ('status', MultipleChoicesDropdownFilter),
        ('order_date', DjangoDateRangeFilter),
        ('product', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    search_fields = ('pd_number', 'product__name', 'barcode_obj__code')
    autocomplete_fields = ['product', 'barcode_obj']
    inlines = [ProductionMaterialUsageInline,ProductionLogInline]
    date_hierarchy = 'order_date' # ✅ เพิ่มบรรทัดนี้ค่ะ
    readonly_fields = ('pd_number','quantity_actual',  'created_by', 'status', 'machine_display')
    
    actions = ['mark_as_completed']

    @admin.display(description="เครื่องจักร")
    def machine_display(self, obj):
        # ประเภทเครื่องจักรจาก O4 ตามบาร์โค้ด/สินค้าของใบ — production_order_form.js อัปเดต span นี้ทันทีที่เปลี่ยนบาร์
        text = '-'
        if obj and obj.product_id:
            text = machine_capacity_summary(machine_capacities_for(obj.product_id, obj.barcode_obj))[0]
        return format_html('<span id="pd-machine-display">{}</span>', text)

    class Media:
        js = (
            'js/production_order_form.js',
            'js/admin_sum_selected.js',
        ) # เรียกไฟล์ JS มาใช้งาน

    # ✅ ต้องมีฟังก์ชันนี้ และ Indent (ย่อหน้า) ให้ตรงกับฟังก์ชันอื่นในคลาสครับ
    @admin.action(description="✅ เปลี่ยนสถานะเป็น: เสร็จงาน/ปิดงาน")
    def mark_as_completed(self, request, queryset):
        queryset.update(status='Completed')
        self.message_user(request, f"ปิดงานผลิตสำเร็จ {queryset.count()} รายการแล้วค่ะ")

    def response_change(self, request, obj):
        if "_complete_order" in request.POST:
            obj.status = 'Completed'
            obj.save()
            self.message_user(request, f"ปิดงานผลิต {obj.pd_number} เรียบร้อยแล้ว")
            return HttpResponseRedirect(".")
        return super().response_change(request, obj)

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/print/', self.admin_site.admin_view(self.print_view), name='stocks_productionorder_print'),
            path('production-info/', self.admin_site.admin_view(self.production_info_view),
                 name='stocks_productionorder_production_info'),
        ]
        return custom_urls + super().get_urls()

    def production_info_view(self, request):
        """production_order_form.js: สินค้า <-> บาร์โค้ด <-> สูตร <-> ส่วนประกอบ ในฟอร์มใบสั่งผลิต
        trigger = ช่องที่ผู้ใช้เพิ่งเปลี่ยน: barcode (ตั้งสินค้า+สูตรตามบาร์), product (บาร์ตาม production_barcode_choices + สูตร),
        bom/qty/init (คงสินค้า/บาร์/สูตรเดิม แค่คำนวณส่วนประกอบใหม่)"""
        from django.http import JsonResponse
        from urllib.parse import urlencode
        if not self.has_view_or_change_permission(request):
            return JsonResponse({'error': 'ไม่มีสิทธิ์'}, status=403)
        g = request.GET
        trigger = g.get('trigger', '')
        pid = (g.get('product_id') or '').strip()
        bid = (g.get('barcode_id') or '').strip()
        bom_id = (g.get('bom_id') or '').strip()
        picking = trigger in ('product', 'barcode')

        barcode = None
        if bid.isdigit():
            barcode = ProductBarcode.objects.select_related('product').filter(pk=int(bid)).first()
        if trigger == 'barcode' and barcode:
            pid = str(barcode.product_id)
        if not pid.isdigit():
            return JsonResponse({})
        product = Product.objects.filter(pk=int(pid)).first()
        if not product:
            return JsonResponse({})
        if not product.has_bom:
            return JsonResponse({'error': f"สินค้า '{product.name}' ไม่ได้ติ๊ก มีBOM จึงสั่งผลิตไม่ได้"})

        if barcode is not None and barcode.product_id != product.pk:
            barcode = None
        if barcode is None and trigger == 'product':
            choices = production_barcode_choices(product.pk)
            barcode = choices[0] if choices else None

        boms = list(BOM.objects.filter(product=product).select_related('product', 'customer').order_by('-id'))
        bom = None
        if picking:
            bom = production_bom_for(product, barcode)
        elif bom_id.isdigit():
            bom = next((b for b in boms if b.pk == int(bom_id)), None)

        try:
            qty = Decimal((g.get('qty') or '0').strip() or '0')
            if not qty.is_finite() or qty < 0 or qty > Decimal('1e12'):
                qty = Decimal('0')
        except Exception:
            qty = Decimal('0')

        def fmt(v):
            text = f"{v:,.4f}"
            return text.rstrip('0').rstrip('.') if '.' in text else text

        ingredients = []
        if bom:
            for ing in bom.ingredients.select_related('material', 'barcode_obj').all():
                per_unit = ing.quantity_base
                ingredients.append({
                    'name': ing.material.name,
                    'barcode': ing.barcode_obj.code if ing.barcode_obj_id else '',
                    'per_unit': fmt(per_unit),
                    'total': fmt(per_unit * qty),
                    'unit': ing.material.unit,
                    'is_scrap': ing.is_scrap,
                })

        # บาร์โค้ดที่เลือกไม่มีสูตรของตัวเอง (ชื่อสูตร == รหัสบาร์) -> เตือน + ปุ่มสร้างสูตร (กรอกสินค้า/ชื่อสูตรให้)
        missing_bom = None
        if barcode and not BOM.objects.filter(product=product, name=barcode.code, customer__isnull=True).exists():
            missing_bom = {
                'code': barcode.code,
                'create_url': reverse('admin:stocks_bom_add') + '?' + urlencode({'product': product.pk, 'name': barcode.code}),
            }

        return JsonResponse({
            'machine': machine_capacity_summary(machine_capacities_for(product.pk, barcode))[0],
            'product': {'id': product.pk, 'text': str(product)},
            'barcode': {'id': barcode.pk, 'text': str(barcode)} if barcode else None,
            'boms': [{'id': b.pk, 'text': str(b)} for b in boms],
            'bom_id': bom.pk if bom else None,
            'ingredients': ingredients,
            'missing_bom': missing_bom,
        })

    def print_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            from django.http import Http404
            raise Http404("ไม่พบใบสั่งผลิตนี้")
        context = {
            **self.admin_site.each_context(request),
            'obj': obj,
            'materials': obj.material_usages.select_related('raw_material').all(),
            'title': f"ใบสั่งผลิต {obj.pd_number}",
        }
        return TemplateResponse(request, 'admin/production_order_print.html', context)

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        # ⚠️ ห้ามฝัง <script> ผ่าน context['title'] เพราะ Unfold (Tailwind theme) ไม่ได้การันตีว่า
        # {{ title }} จะถูก echo ออกมาใน body เหมือน Django admin เดิม (title ไปโผล่แค่ <title> บาง view)
        # ใช้วิธีเดียวกับ DocumentLockMixin คือฉีดสคริปต์เข้า response.content ก่อน </body> โดยตรง แน่นอนกว่า
        response = super().render_change_form(request, context, add, change, form_url, obj)
        if obj and change:
            print_url = reverse('admin:stocks_productionorder_print', args=[obj.pk])
            script = f"""
                <script>
                    django.jQuery(document).ready(function() {{
                        var target = django.jQuery('#submit-row .flex-col-reverse');
                        if (!target.length) {{ target = django.jQuery('#submit-row'); }}
                        var completeBtn = '<input type="submit" value="ปิดงานผลิต (Complete)" name="_complete_order" style="background: #28a745; color: white; height: 35px; margin-right: 10px; border-radius: 4px; border: none; cursor: pointer; padding: 0 20px; font-weight: bold;">';
                        var printBtn = '<a href="{print_url}" target="_blank" style="display:inline-block; background:#17a2b8; color:white; height:35px; line-height:35px; margin-right:10px; border-radius:4px; border:none; cursor:pointer; padding:0 20px; font-weight:bold; text-decoration:none;">🖨️ พิมพ์ใบสั่งผลิต</a>';
                        target.prepend(completeBtn);
                        target.prepend(printBtn);
                    }});
                </script>
            """
            response.render()
            response.content = response.content.replace(b'</body>', script.encode('utf-8') + b'</body>', 1)
        return response


    def save_model(self, request, obj, form, change):
        # ✅ 1. กรณีเปลี่ยน BOM (ให้ล้างของเก่า ดึงของใหม่)
        if change and 'bom' in form.changed_data:
            # ใช้ชื่อที่เปรมตั้งไว้ใน related_name
            obj.material_usages.all().delete() 
            
            super().save_model(request, obj, form, change)
            
            if hasattr(obj, 'load_materials_from_bom'):
                obj.load_materials_from_bom()
            return

        # ✅ 2. กรณีสร้างใบใหม่
        elif not change and obj.bom:
            super().save_model(request, obj, form, change)
            if hasattr(obj, 'load_materials_from_bom'):
                obj.load_materials_from_bom()
            return

        super().save_model(request, obj, form, change)

    def get_diff(self, obj):
        planned = obj.quantity_planned
        actual = obj.quantity_actual
        return color_diff(actual - planned)
    get_diff.short_description = "สถานะผลิต"

    def create_child_production_order(self, usage, user):
        """สร้างใบสั่งผลิตต่อเนื่องสำหรับวัตถุดิบที่มี BOM ของตัวเอง (cascade จากใบสั่งผลิตนี้)"""
        import math
        material = usage.raw_material
        if not material.has_bom:
            return "NOT_MANUFACTURED"
        if not BOM.objects.filter(product=material).exists():
            return "NO_BOM_FORMULA"
        qty = usage.actual_qty_to_use
        if qty <= 0:
            return "ZERO_QTY"
        try:
            # ต่อท้ายหมายเหตุเดิมของใบแม่ (เช่น "Auto PD จาก SO: ...") ไม่ทับของเดิม
            # เพื่อให้ไล่ที่มาย้อนกลับได้จากใบลูกใบเดียว เว้นแต่ผู้ใช้ลบหมายเหตุเดิมออกเองก่อน save
            parent = usage.production_order
            ref_line = f"Auto PD จาก PD: {parent.pd_number}"
            notes = f"{parent.notes}\n{ref_line}" if parent.notes else ref_line
            new_pd = ProductionOrder(
                product=material,
                quantity_planned=math.ceil(qty),
                status='Draft',
                order_date=datetime.date.today(),
                created_by=user,
                notes=notes
            )
            new_pd.save()
            return new_pd
        except Exception:
            return "SAVE_ERROR"

    def save_formset(self, request, form, formset, change):
        from .models import ProductionLog, ProductionMaterialUsage
        from django.db.models import Sum

        # ✅ 1. เคลียร์รายการที่ติ๊ก Delete (แบบปลอดภัย)
        # ใช้ deleted_forms แทน deleted_objects เพื่อป้องกัน AttributeError
        for delete_form in formset.deleted_forms:
            if delete_form.instance.pk:
                delete_form.instance.delete()

        # ✅ 2. บันทึก/แก้ไข รายการที่เหลือ
        instances = formset.save(commit=False)
        cascade_success = 0
        cascade_fail = []
        for instance in instances:
            # ถ้าเป็น Log และยังไม่มีคนบันทึก ให้ใส่ชื่อ user คนปัจจุบัน
            if isinstance(instance, ProductionLog):
                if not instance.user_id:
                    instance.user = request.user
            instance.save()

            # ติ๊ก "ผลิตทันที (Auto PD)" ในรายการวัตถุดิบ -> สร้างใบสั่งผลิตต่อเนื่องให้วัตถุดิบตัวนี้
            if isinstance(instance, ProductionMaterialUsage) and instance.auto_produce and not instance.is_produced:
                result = self.create_child_production_order(instance, request.user)
                if isinstance(result, ProductionOrder):
                    instance.is_produced = True
                    instance.save()
                    cascade_success += 1
                else:
                    instance.auto_produce = False
                    instance.save()
                    cascade_fail.append(f"{instance.raw_material.name} ({result})")
        formset.save_m2m()

        # ✅ 3. เฉพาะกรณีเป็นตาราง ProductionLog ให้คำนวณยอดสะสมใหม่
        if formset.model == ProductionLog:
            obj = formset.instance
            total_finished = obj.production_logs.aggregate(s=Sum('quantity_finished'))['s'] or 0
            obj.quantity_actual = total_finished
            obj.save()

        if cascade_success:
            self.message_user(request, f"✅ สร้างใบสั่งผลิตต่อเนื่องสำเร็จ {cascade_success} รายการ", messages.SUCCESS)
        if cascade_fail:
            self.message_user(request, "⚠️ ข้ามรายการที่สร้างใบสั่งผลิตต่อเนื่องไม่ได้ (ไม่มี BOM/ไม่ใช่สินค้าผลิตเอง): " + ", ".join(cascade_fail), messages.WARNING)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # 🎯 ดึง obj (ข้อมูลใบผลิตนี้) ออกมาจาก kwargs (Django จะใส่มาให้เอง)
        obj = kwargs.get('obj')

        # 1. กรองสินค้า: เอาเฉพาะที่มี BOM
        if db_field.name == "product":
            from .models import Product
            kwargs["queryset"] = Product.objects.filter(has_bom=True)

        # 2. กรองสูตร BOM: ให้ตรงกับสินค้าในใบนี้ (หน้าเพิ่มใหม่ production_order_form.js เติมตัวเลือกตามสินค้าที่เลือกให้)
        # POST ต้องรับได้ทุกสูตร เพราะผู้ใช้อาจเปลี่ยนสินค้าในหน้า — model clean() เช็กว่าสูตรเป็นของสินค้าเอง
        if db_field.name == "bom" and request.method == 'GET':
            resolved = request.resolver_match
            object_id = resolved.kwargs.get('object_id') if resolved else None
            product_id = request.GET.get('product', '')
            if object_id:
                current = self.get_object(request, object_id)
                product_id = current.product_id if current else None
            if str(product_id or '').isdigit():
                kwargs["queryset"] = BOM.objects.filter(product_id=product_id)
            else:
                kwargs["queryset"] = BOM.objects.none()
        
        # 🎯 ห้ามใส่ obj ลงใน super() นะครับ! 
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    


class BuyPriceRangeFilter(admin.SimpleListFilter):
    title = 'ช่วงราคาทุน'
    parameter_name = 'price_range'

    def lookups(self, request, model_admin):
        return [
            ('0-100', '0 - 100 บาท'),
            ('101-500', '101 - 500 บาท'),
            ('501-1000', '501 - 1,000 บาท'),
            ('1001-plus', 'มากกว่า 1,000 บาท'),
        ]

    def queryset(self, request, queryset):
        if self.value() == '0-100': return queryset.filter(buy_price__lte=100)
        if self.value() == '101-500': return queryset.filter(buy_price__gt=100, buy_price__lte=500)
        if self.value() == '501-1000': return queryset.filter(buy_price__gt=500, buy_price__lte=1000)
        if self.value() == '1001-plus': return queryset.filter(buy_price__gt=1000)
        return queryset

class AdvanceOrderRuleForm(forms.ModelForm):
    class Meta:
        model = AdvanceOrderRule
        fields = '__all__'
        widgets = {
            'order_type': forms.RadioSelect,
        }


@admin.register(AdvanceOrderRule)
class AdvanceOrderRuleAdmin(UnfoldModelAdmin):
    form = AdvanceOrderRuleForm
    list_display = ('fo_number', 'order_type', 'product', 'quantity', 'frequency_days', 'next_run_date', 'end_date')
    list_filter = (('order_type', MultipleChoicesDropdownFilter),)
    search_fields = ('fo_number', 'product__name')
    readonly_fields = ('fo_number',)
    # barcode_obj ไม่ใช้ autocomplete — ให้ JS (advance_order_rule_form.js) คุมตัวเลือกทั้งหมด
    # จำกัดเฉพาะบาร์โค้ดของสินค้าที่เลือกเท่านั้น (ผ่าน /api/product-barcodes/)
    autocomplete_fields = ['product', 'bom', 'supplier']
    fields = ('fo_number', 'order_type', 'product', 'barcode_obj', 'bom', 'supplier', 'quantity', 'frequency_days', 'end_date', 'next_run_date')

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        product_id = request.GET.get('product')
        if product_id:
            initial['product'] = product_id
            initial['order_type'] = 'PURCHASE'
        return initial

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'barcode_obj':
            # จำกัดตัวเลือกให้เห็นเฉพาะบาร์โค้ดของสินค้าที่เลือกไว้แล้วเท่านั้น (แก้ไข/prefill จาก ?product=)
            # กรณีหน้าเพิ่มใหม่ที่ยังไม่รู้สินค้า ให้ว่างไว้ก่อน แล้วให้ JS เติมตัวเลือกให้เองหลังเลือกสินค้า
            resolved = request.resolver_match
            object_id = resolved.kwargs.get('object_id') if resolved else None
            product_id = request.GET.get('product')
            if object_id:
                obj = self.get_object(request, object_id)
                product_id = obj.product_id if obj else None
            if product_id:
                kwargs['queryset'] = ProductBarcode.objects.filter(product_id=product_id)
            else:
                kwargs['queryset'] = ProductBarcode.objects.none()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    class Media:
        js = ('js/advance_order_rule_form.js',)


@admin.register(StockForecast)
class StockForecastAdmin(UnfoldModelAdmin):
    list_display = ('name', 'category', 'stock_quantity', 'get_weekly', 'get_2weekly', 'get_monthly', 'get_3monthly', 'get_add_button')
    list_filter = (
        ('category', AutocompleteSelectMultipleFilter),
        ('suppliers', AutocompleteSelectMultipleFilter),
        ('tags', AutocompleteSelectMultipleFilter),
        BuyPriceRangeFilter,
    )
    list_filter_submit = True
    search_fields = ('name', 'barcodes__code', 'tags__name')
    list_select_related = ('category',)

    def get_queryset(self, request):
        # หน้านี้เป็นการคาดการณ์การใช้สินค้า จึงกรองเฉพาะ "สินค้าที่มีสต๊อกจริง" เสมอ (ไม่มีตัวเลือกปิด)
        return super().get_queryset(request).filter(is_product=True).distinct()

    def _forecast(self, obj, period_days):
        # cache เหตุการณ์ย้อนหลังไว้ที่ object เพราะ list_display เรียกทีละคอลัมน์ต่อแถวเดิม
        # (ไม่งั้นจะ query ยอดขาย/ยอดใช้ผลิตซ้ำ 4 รอบต่อ 1 แถว)
        if not hasattr(obj, '_forecast_events_cache'):
            obj._forecast_events_cache = _historical_usage_events(obj, datetime.date.today())
        return _forecast_for_period(obj._forecast_events_cache, datetime.date.today(), period_days)

    @admin.display(description="weekly")
    def get_weekly(self, obj):
        return self._forecast(obj, 7)

    @admin.display(description="2weekly")
    def get_2weekly(self, obj):
        return self._forecast(obj, 14)

    @admin.display(description="monthly")
    def get_monthly(self, obj):
        return self._forecast(obj, 30)

    @admin.display(description="3monthly")
    def get_3monthly(self, obj):
        return self._forecast(obj, 90)

    @admin.display(description="+")
    def get_add_button(self, obj):
        url = reverse('admin:stocks_advanceorderrule_add') + f'?product={obj.pk}'
        return format_html('<a href="{}" style="font-weight:bold; font-size:16px;">+</a>', url)


@admin.register(StockPlanning)
class StockPlanningAdmin(ColumnTotalsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    column_totals_auto_limit = 0  # คอลัมน์คำนวณหนักต่อแถว -> ให้กดคำนวณยอดรวมเอง
    list_display = ('name', 'category', 'stock_quantity', 'min_stock', 'get_pending_in', 'get_pending_out', 'get_pending_prod', 'get_available', 'buy_price', 'get_total_inventory_value')
    list_filter = (
        ('category', AutocompleteSelectMultipleFilter),
        ('suppliers', AutocompleteSelectMultipleFilter),
        ('tags', AutocompleteSelectMultipleFilter),
        ProductOnlyFilter,
        BuyPriceRangeFilter,
    )
    list_filter_submit = True
    search_fields = ('name', 'barcodes__code', 'tags__name')
    actions = ['export_to_excel']

    list_select_related = ('category',)

    _ACTIVE_PO = ['Draft', 'Pending', 'Confirmed', 'Ordered', 'Paid', 'Loaded', 'Departed', 'Arrived', 'Received', 'Partially Received']
    _ACTIVE_SO = ['Draft', 'Confirmed', 'Shipped']
    _ACTIVE_PD = ['Draft', 'Started', 'Finished']

    def get_queryset(self, request):
        from .models import PurchaseItem, SalesItem, ProductionOrder, ProductionMaterialUsage
        qs = super().get_queryset(request)

        pending_in_sq = PurchaseItem.objects.filter(
            product=OuterRef('pk'),
            purchase_order__status__in=self._ACTIVE_PO,
        ).values('product').annotate(
            t=Sum(Greatest(F('quantity_ordered') - F('quantity_received'), Value(0)))
        ).values('t')

        pending_out_sq = SalesItem.objects.filter(
            product=OuterRef('pk'),
            sales_order__status__in=self._ACTIVE_SO,
        ).values('product').annotate(
            t=Sum(Greatest(F('quantity_ordered') - F('quantity_shipped'), Value(0)))
        ).values('t')

        pending_receipt_sq = ProductionOrder.objects.filter(
            product=OuterRef('pk'),
            status__in=self._ACTIVE_PD,
        ).values('product').annotate(
            t=Sum(Greatest(F('quantity_planned') - F('quantity_actual'), Value(0)))
        ).values('t')

        pending_usage_sq = ProductionMaterialUsage.objects.filter(
            raw_material=OuterRef('pk'),
            production_order__status__in=self._ACTIVE_PD,
        ).values('raw_material').annotate(
            # actual_qty_to_use/used_so_far เป็น DecimalField ต้องระบุ output_field ให้ Value(0) ชัดเจน
            # ไม่งั้น Django จะ error "mixed types: DecimalField, IntegerField"
            t=Sum(Greatest(F('actual_qty_to_use') - F('used_so_far'), Value(0, output_field=DecimalField())))
        ).values('t')

        # .distinct() กัน row ซ้ำเวลา filter ผ่าน tags/suppliers (M2M join)
        return qs.annotate(
            _pending_in=Coalesce(Subquery(pending_in_sq, output_field=DecimalField()), Value(0), output_field=DecimalField()),
            _pending_out=Coalesce(Subquery(pending_out_sq, output_field=DecimalField()), Value(0), output_field=DecimalField()),
            _pending_receipt=Coalesce(Subquery(pending_receipt_sq, output_field=DecimalField()), Value(0), output_field=DecimalField()),
            _pending_usage=Coalesce(Subquery(pending_usage_sq, output_field=DecimalField()), Value(0), output_field=DecimalField()),
        ).distinct()

    def _net(self, obj):
        p_in = int(obj._pending_in or 0)
        p_out = int(obj._pending_out or 0)
        p_receipt = int(obj._pending_receipt or 0)
        p_usage = int(obj._pending_usage or 0)
        return obj.stock_quantity + p_in - p_out + (p_receipt - p_usage)

    def get_pending_in(self, obj):
        return int(obj._pending_in or 0)
    get_pending_in.short_description = "แผนรับ (PO)"

    def get_pending_out(self, obj):
        return int(obj._pending_out or 0)
    get_pending_out.short_description = "แผนส่ง (SO)"

    def get_pending_prod(self, obj):
        net = int((obj._pending_receipt or 0) - (obj._pending_usage or 0))
        if net == 0:
            return 0
        color = "#28a745" if net > 0 else "#dc3545"
        return format_html('<span style="color: {};">{}</span>', color, net)
    get_pending_prod.short_description = "แผนผลิต (PD)"

    def get_available(self, obj):
        total = self._net(obj)
        color = "red" if total < 0 else "blue"
        return format_html('<b style="color: {};">{}</b>', color, total)
    get_available.short_description = "คาดการณ์ (Plan)"

    def get_total_inventory_value(self, obj):
        available_total = float(self._net(obj))
        total_value = available_total * float(obj.buy_price or 0)
        color = "#fd7e14" if total_value < 0 else "#212529"
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            "{:,.2f}".format(total_value),
        )
    get_total_inventory_value.short_description = "มูลค่ารวม"

    def get_urls(self):
        custom_urls = [
            path('timeline/', self.admin_site.admin_view(self.timeline_view), name='stocks_stockplanning_timeline'),
            path('timeline/print/', self.admin_site.admin_view(self.timeline_print_view), name='stocks_stockplanning_timeline_print'),
        ]
        return custom_urls + super().get_urls()

    def timeline_view(self, request):
        data = self._timeline_data(request)
        context = {
            **self.admin_site.each_context(request),
            'title': '📅 Timeline Stock',
            'opts': self.model._meta,
            **data,
        }
        return TemplateResponse(request, 'admin/stock_timeline.html', context)

    def timeline_print_view(self, request):
        """หน้าพิมพ์ Timeline stock: ตารางล้วนๆ ไม่มี chrome ของแอดมิน (เหมือนหน้าพิมพ์ใบสั่งซื้อ/ขาย)"""
        data = self._timeline_data(request)
        return TemplateResponse(request, 'admin/stock_timeline_print.html', data)

    def _timeline_data(self, request):
        """
        คำนวณข้อมูล Timeline stock (rows + gridlines) ใช้ร่วมกันทั้งหน้าเว็บปกติ (timeline_view)
        และหน้าพิมพ์ (timeline_print_view) เพื่อให้ตารางตรงกันเป๊ะๆ ไม่ต้องคำนวณซ้ำสองที่

        กราฟ Gantt แบบ % position แสดงสต็อกปัจจุบันที่จุดเริ่ม แล้ว plot รายการรับ/ส่ง/ผลิต
        ที่ยัง pending อยู่ ตามวันที่ประมาณการ (PO: order_date + delivery_lead_time, SO: order_date,
        PD รับ: order_date + production_lead_time, PD เบิกวัตถุดิบ: order_date ของใบสั่งผลิต)
        จนถึงยอดคาดการณ์สุดท้าย ณ วันสิ้นสุดช่วงที่เลือก — เหตุการณ์ที่เกินช่วงที่แสดงจะไม่ถูกนับเลย
        เพื่อให้ยอดคาดการณ์ตรงกับสิ่งที่เห็นบนหน้าจอ
        """
        from django.core.paginator import Paginator
        from .models import PurchaseItem, SalesItem, ProductionOrder, ProductionMaterialUsage

        today = datetime.date.today()
        try:
            start_date = datetime.date.fromisoformat(request.GET.get('start', ''))
        except ValueError:
            start_date = today
        try:
            end_date = datetime.date.fromisoformat(request.GET.get('end', ''))
        except ValueError:
            end_date = start_date + timedelta(days=60)
        if end_date <= start_date:
            end_date = start_date + timedelta(days=60)
        total_days = max((end_date - start_date).days, 1)

        q = request.GET.get('q', '').strip()
        # ⚠️ ใช้ queryset เปล่า ๆ (ไม่เรียก self.get_queryset ของ get_queryset ด้านบน) เพราะอันนั้นมี
        # subquery annotate _pending_in/out/receipt/usage ที่หนักและไม่ได้ใช้ในหน้านี้เลย —
        # หน้านี้คำนวณ event เองแยกด้านล่างอยู่แล้ว ตัดออกให้เบาและเร็วขึ้น
        qs = self.model.objects.select_related('category').order_by('name')

        # Filters (เหมือนหน้า Forecast): category / ประเภทรายการ / supplier / ช่วงราคาทุน
        category_id = request.GET.get('category', '').strip()
        if category_id:
            qs = qs.filter(category_id=category_id)

        is_product = request.GET.get('is_product', '').strip()
        if is_product == 'false':
            qs = qs.filter(is_product=False)
        elif is_product == 'all':
            pass
        else:
            qs = qs.filter(is_product=True)  # default เหมือน ProductOnlyFilter

        supplier_id = request.GET.get('supplier', '').strip()
        if supplier_id:
            qs = qs.filter(suppliers__id=supplier_id).distinct()

        tag_ids = [t for t in request.GET.getlist('tag') if t.strip()]
        if tag_ids:
            qs = qs.filter(tags__id__in=tag_ids).distinct()

        price_range = request.GET.get('price_range', '').strip()
        if price_range == '0-100':
            qs = qs.filter(buy_price__lte=100)
        elif price_range == '101-500':
            qs = qs.filter(buy_price__gt=100, buy_price__lte=500)
        elif price_range == '501-1000':
            qs = qs.filter(buy_price__gt=500, buy_price__lte=1000)
        elif price_range == '1001-plus':
            qs = qs.filter(buy_price__gt=1000)

        if q:
            qs, _ = self.get_search_results(request, qs, q)

        paginator = Paginator(qs, 200)
        page_obj = paginator.get_page(request.GET.get('page', 1))
        products = list(page_obj.object_list)
        product_ids = [p.pk for p in products]
        products_by_id = {p.pk: p for p in products}

        events_by_product = {pid: [] for pid in product_ids}

        po_rows = PurchaseItem.objects.filter(
            product_id__in=product_ids,
            purchase_order__status__in=self._ACTIVE_PO,
        ).annotate(
            remaining=Greatest(F('quantity_ordered') - F('quantity_received'), Value(0))
        ).filter(remaining__gt=0).values(
            'product_id', 'remaining', 'purchase_order_id', 'purchase_order__order_date', 'purchase_order__po_number'
        )

        so_rows = SalesItem.objects.filter(
            product_id__in=product_ids,
            sales_order__status__in=self._ACTIVE_SO,
        ).annotate(
            remaining=Greatest(F('quantity_ordered') - F('quantity_shipped'), Value(0))
        ).filter(remaining__gt=0).values(
            'product_id', 'remaining', 'sales_order_id', 'sales_order__order_date', 'sales_order__so_number'
        )

        pd_rows = ProductionOrder.objects.filter(
            product_id__in=product_ids,
            status__in=self._ACTIVE_PD,
        ).annotate(
            remaining=Greatest(F('quantity_planned') - F('quantity_actual'), Value(0))
        ).filter(remaining__gt=0).values('id', 'product_id', 'remaining', 'order_date', 'pd_number')

        usage_rows = ProductionMaterialUsage.objects.filter(
            raw_material_id__in=product_ids,
            production_order__status__in=self._ACTIVE_PD,
        ).annotate(
            remaining=Greatest(F('actual_qty_to_use') - F('used_so_far'), Value(0, output_field=DecimalField()))
        ).filter(remaining__gt=0).values(
            'raw_material_id', 'remaining', 'production_order_id',
            'production_order__order_date', 'production_order__pd_number',
        )

        # เก็บ (วันที่, +/-จำนวน, เอกสารอ้างอิง {label, url}) ไว้โยงกลับไปดูใบสั่งซื้อ/ขาย/ผลิตที่เกี่ยวข้องได้ (คลิกได้)
        for row in po_rows:
            lead = products_by_id[row['product_id']].delivery_lead_time or 0
            event_date = row['purchase_order__order_date'] + timedelta(days=lead)
            ref = {
                'label': f"PO {row['purchase_order__po_number']}",
                'url': f"/admin/stocks/purchaseorder/{row['purchase_order_id']}/change/",
            }
            events_by_product[row['product_id']].append((event_date, int(row['remaining']), ref))

        for row in so_rows:
            ref = {
                'label': f"SO {row['sales_order__so_number']}",
                'url': f"/admin/stocks/salesorder/{row['sales_order_id']}/change/",
            }
            events_by_product[row['product_id']].append((row['sales_order__order_date'], -int(row['remaining']), ref))

        for row in pd_rows:
            lead = products_by_id[row['product_id']].production_lead_time or 0
            event_date = row['order_date'] + timedelta(days=lead)
            ref = {
                'label': f"PD {row['pd_number']}",
                'url': f"/admin/stocks/productionorder/{row['id']}/change/",
            }
            events_by_product[row['product_id']].append((event_date, int(row['remaining']), ref))

        for row in usage_rows:
            ref = {
                'label': f"PD {row['production_order__pd_number']}",
                'url': f"/admin/stocks/productionorder/{row['production_order_id']}/change/",
            }
            events_by_product[row['raw_material_id']].append(
                (row['production_order__order_date'], -int(row['remaining']), ref)
            )

        # FO: กฎสั่งซื้อ/สั่งผลิตล่วงหน้า (F3) ที่ยังไม่เกิดเป็น PO/PD จริง — โชว์แค่ "รอบถัดไป" ของแต่ละกฎ
        # เป็นยอดคาดการณ์บนกราฟ Timeline เท่านั้น ไม่นับรวมในยอด "คาดการณ์ (Plan)" ของหน้า F1/รายการหลัก
        fo_rules = AdvanceOrderRule.objects.filter(product_id__in=product_ids).exclude(
            end_date__isnull=False, end_date__lt=F('next_run_date')
        )
        for rule in fo_rules:
            product_obj = products_by_id[rule.product_id]
            lead = (product_obj.delivery_lead_time if rule.order_type == 'PURCHASE' else product_obj.production_lead_time) or 0
            event_date = rule.next_run_date + timedelta(days=lead)
            ref = {
                'label': f"FO {rule.fo_number}",
                'url': f"/admin/stocks/advanceorderrule/{rule.pk}/change/",
            }
            events_by_product[rule.product_id].append((event_date, int(rule.quantity), ref))

        def fmt_qty(n):
            """ย่อเลขจำนวนมาก: 12,500 -> 12.5K, 3,200,000 -> 3.2M (ทศนิยม 1 ตำแหน่ง) — เอาไว้ให้ label ในกราฟไม่ยาวเกิน"""
            n = int(n)
            a = abs(n)
            if a >= 1_000_000:
                s = f"{a / 1_000_000:.1f}M"
            elif a >= 1_000:
                s = f"{a / 1_000:.1f}K"
            else:
                s = str(a)
            return f"-{s}" if n < 0 else s

        def make_point(pct, balance, delta=None, event_date=None, refs=None):
            return {
                'pct': round(pct, 2),
                'date': event_date,
                'balance': balance,
                'delta': delta,
                'balance_fmt': fmt_qty(balance),
                'balance_full': f"{balance:,}",
                'delta_fmt': fmt_qty(delta) if delta is not None else None,
                'delta_full': f"{delta:+,}" if delta is not None else None,
                'refs': refs or [],
                'refs_text': ', '.join(r['label'] for r in refs) if refs else None,
            }

        rows = []
        for product in products:
            # เหตุการณ์ที่เกินวันสิ้นสุดช่วง → ตัดทิ้งไปเลย ไม่นับ (ยอดคาดการณ์ต้องตรงกับที่เห็นในกราฟ)
            # เหตุการณ์ที่ค้าง (วันที่ผ่านมาแล้วแต่ยัง pending) → นับที่จุดเริ่ม (start_date)
            # เก็บเลขที่เอกสาร (PO/SO/PD) ของทุกรายการที่ถูก net รวมกันในวันเดียวกันไว้ด้วย ไว้โชว์ตอน hover
            daily_delta = {}
            daily_refs = {}
            for event_date, delta, ref in events_by_product.get(product.pk, []):
                if event_date > end_date:
                    continue
                clamped = max(event_date, start_date)
                daily_delta[clamped] = daily_delta.get(clamped, 0) + delta
                daily_refs.setdefault(clamped, []).append(ref)

            running = product.stock_quantity
            points = [make_point(0.0, running)]
            for event_date in sorted(daily_delta):
                delta = daily_delta[event_date]
                running += delta
                pct = (event_date - start_date).days / total_days * 100
                points.append(make_point(pct, running, delta, event_date, daily_refs.get(event_date)))

            if points[-1]['pct'] < 100:
                points.append(make_point(100.0, running))

            rows.append({'product': product, 'points': points})

        querystring = request.GET.copy()
        querystring.pop('page', None)

        # เส้นแบ่งแนวตั้งตามวันที่: เส้นบางทุกวัน + เส้นเข้ม (dashed) ทุก 5 วันไว้จับตำแหน่งง่ายๆ
        # คำนวณครั้งเดียวสำหรับทั้งตาราง (ไม่ผูกกับแต่ละแถว) เพื่อไม่ให้ช้าตอน 200 แถว
        strong_every = 5
        day_step = 1 if total_days <= 120 else strong_every
        gridlines = []
        d = 0
        while d <= total_days:
            gridlines.append({
                'pct': round(d / total_days * 100, 2),
                'date': start_date + timedelta(days=d),
                'strong': (d % strong_every == 0),
            })
            d += day_step
        # ⚠️ วันสุดท้ายของช่วง (d == total_days) จะได้ pct=100 เป๊ะเสมอจาก loop ข้างบนอยู่แล้ว แต่ไม่ได้
        # แปลว่ามันจะ strong=True เสมอ (เช่น total_days=29 → 29 % 5 != 0) ถ้าปล่อยแบบนั้นป้ายวันที่สุดท้าย
        # จะหายไปเฉยๆ (ดูว่างๆ ตรงขอบขวา) ต้องบังคับให้ตัวสุดท้ายเป็น strong เสมอ ไม่ว่าจะ append ใหม่หรือมีอยู่แล้ว
        if gridlines[-1]['pct'] < 100:
            gridlines.append({'pct': 100.0, 'date': end_date, 'strong': True})
        else:
            gridlines[-1]['strong'] = True
        # ป้ายวันที่ตัวสุดท้าย ต้องชิดขอบขวา ไม่งั้นโดน overflow:hidden ตัดขาด (ตัวอื่นชิดซ้ายของเส้นอยู่แล้วโดย default)
        strong_ticks = [g for g in gridlines if g['strong']]
        if strong_ticks:
            strong_ticks[-1]['tick_align'] = 'end'

        # สัดส่วนความกว้างแต่ละช่วงระหว่างป้ายวันที่ (สำหรับ grid-template-columns ในหน้าพิมพ์ —
        # ใช้ layout แบบ grid ธรรมดาแทน position:absolute เพราะ Chrome มีบั๊กไม่วาดข้อความที่ position:absolute
        # ซ้ำใน <thead> ที่ repeat ข้ามหน้ากระดาษ (เส้น grid ที่ไม่มีตัวอักษรวาดซ้ำได้ปกติ แต่ป้ายวันที่ที่มีตัวอักษรไม่วาด)
        # ⚠️ คอลัมน์ของแต่ละวันที่ต้องเป็นช่วง "หลัง" ตัวมันเอง (ไปจนถึงวันที่ถัดไป) ไม่ใช่ช่วง "ก่อน" ตัวมันเอง
        # เพราะ label ถูก left-align ไว้ที่ต้นคอลัมน์ (ให้อยู่หลังเส้นเหมือนจุดข้อมูลในแถว) — ถ้าจับคู่ผิดฝั่ง
        # ป้ายวันที่จะไปโผล่ตรงตำแหน่งวันก่อนหน้าแทน ยิ่งวันหลังๆ ยิ่งเห็นเพี้ยนชัด (แถมคอลัมน์แรกจะกว้าง=0 ด้วย
        # เพราะวันแรกอยู่ที่ 0% อยู่แล้ว)
        tick_cells = []
        for _i, _t in enumerate(strong_ticks):
            _next_pct = strong_ticks[_i + 1]['pct'] if _i + 1 < len(strong_ticks) else 100.0
            tick_cells.append({'date': _t['date'], 'width_pct': round(_next_pct - _t['pct'], 4)})

        # สรุป filter ที่ใช้อยู่เป็นข้อความ (ไว้โชว์เป็นหัวกระดาษตอนพิมพ์ แทนฟอร์ม filter ที่กดเลือกได้จริง)
        filter_summary_parts = [f"ช่วงเวลา {start_date:%d/%m/%Y} - {end_date:%d/%m/%Y}"]
        if q:
            filter_summary_parts.append(f'ค้นหา "{q}"')
        if category_id:
            cat = ProductCategory.objects.filter(pk=category_id).first()
            if cat:
                filter_summary_parts.append(f"หมวดหมู่ {cat.name}")
        if supplier_id:
            sup = Supplier.objects.filter(pk=supplier_id).first()
            if sup:
                filter_summary_parts.append(f"Supplier {sup.company_name}")
        if tag_ids:
            tag_names = list(ProductTag.objects.filter(pk__in=tag_ids).values_list('name', flat=True))
            if tag_names:
                filter_summary_parts.append(f"Tag {', '.join(tag_names)}")
        if is_product == 'false':
            filter_summary_parts.append("ไม่ใช่สินค้า")
        elif is_product == 'all':
            filter_summary_parts.append("สินค้า+อื่นๆ ทั้งหมด")
        if price_range:
            filter_summary_parts.append(f"ราคาทุน {price_range}")

        return {
            'rows': rows,
            'start_date': start_date,
            'end_date': end_date,
            'gridlines': gridlines,
            'tick_cells': tick_cells,
            'q': q,
            'page_obj': page_obj,
            'querystring': querystring.urlencode(),
            'categories': ProductCategory.objects.order_by('name'),
            'suppliers': Supplier.objects.order_by('company_name'),
            'tags': ProductTag.objects.order_by('name'),
            'f_category': category_id,
            'f_is_product': is_product,
            'f_supplier': supplier_id,
            'f_tag': tag_ids,
            'f_price_range': price_range,
            'filter_summary': ' | '.join(filter_summary_parts),
        }

    class Media:
        js = ('js/admin_sum_selected.js', 'js/stock_view_toggle.js') # เรียกไฟล์ JS มาใช้งาน

@admin.register(ProductCategory)
class ProductCategoryAdmin(UnfoldModelAdmin):
    list_display = ('name', 'products_link')
    search_fields = ('name',)
    readonly_fields = ('products_link',)
    fields = ('name', 'products_link')

    def get_queryset(self, request):
        from django.db.models import Count
        return super().get_queryset(request).annotate(num_products=Count('product'))

    def products_link(self, obj):
        # ✅ ลิงก์ไปหน้ารายการสินค้าที่ filter ตาม category แทนการฝัง inline ทั้งหมด
        # (category ที่มีสินค้าเป็นร้อยรายการทำให้หน้า change ช้ามาก ทั้งตอนโหลดและตอน save
        # เพราะ Django ต้อง build/validate formset ของทุกแถวเสมอ ไม่ว่าจะแก้อะไรก็ตาม)
        if not obj or not obj.pk:
            return "-"
        count = getattr(obj, 'num_products', None)
        if count is None:
            count = obj.product_set.count()
        url = f"/admin/stocks/product/?category__id__exact={obj.pk}"
        return format_html('<a class="button" href="{}">📦 ดูสินค้าในกลุ่มนี้ ({} รายการ)</a>', url, count)
    products_link.short_description = "สินค้าในกลุ่มนี้"

    def changelist_view(self, request, extra_context=None):
        from django.db.models import Count
        # ✅ รวมร่าง: ดึง Tag พร้อมนับจำนวนสินค้า เรียงจากใช้บ่อยสุด (-num_products) และใหม่สุด (-id)
        tags = ProductTag.objects.annotate(num_products=Count('products')).order_by('-num_products', '-id')
        
        # ส่วนหัวของกล่อง Tag Cloud
        tag_html = '<div style="margin-bottom: 20px; padding: 20px; background: #fff; border: 1px solid #ddd; border-radius: 10px; line-height: 2.5; box-shadow: 0 2px 4px rgba(0,0,0,0.05);">'
        tag_html += '<h3 style="margin:0 0 15px 0; color:#333; font-size:18px; border-bottom: 2px solid #eee; padding-bottom: 10px;">🏷️ แท็กยอดนิยม & แท็กมาใหม่ (คลิกเพื่อดูสินค้า)</h3>'
        
        if tags.exists():
            for tag in tags:
                count = tag.num_products
                # ✅ คำนวณขนาด Font: ยิ่งใช้เยอะ ยิ่งตัวใหญ่ (Max 24px, Min 13px)
                # min(count, 10) เพื่อไม่ให้ตัวใหญ่เกินไปจนล้นจอ
                font_size = 13 + (min(count, 10) * 1.1) 
                
                # ลิงก์ไปหน้ารายการสินค้าแบบ Filter Tag ID ทันที
                url = f"/admin/stocks/product/?tags__id__exact={tag.id}"
                
                tag_html += f'''
                    <a href="{url}" style="display: inline-block; margin: 5px 10px; padding: 5px 18px; 
                    background: {tag.color}; color: white; border-radius: 25px; text-decoration: none; 
                    font-weight: bold; font-size: {font_size}px; box-shadow: 2px 2px 5px rgba(0,0,0,0.1); 
                    transition: transform 0.2s; border: 1px solid rgba(0,0,0,0.1);">
                    #{tag.name} <span style="font-size: 11px; opacity: 0.85;">({count})</span>
                    </a>'''
        else:
            tag_html += '<p style="color:#999; padding: 10px;">ยังไม่มีการสร้างแท็กสินค้าในระบบ</p>'
        
        tag_html += '</div>'
        
        # ส่งค่าไปยัง Template ของ Django Admin
        extra_context = extra_context or {}
        extra_context['tag_cloud'] = mark_safe(tag_html)
        return super().changelist_view(request, extra_context=extra_context)

# ---------------------------------------------------------
# Register ProductTag เพื่อให้เมนูโผล่ในหน้า Admin
# ---------------------------------------------------------
class _SafeAutocompleteSelect(AutocompleteSelect):
    """ค่า id ไม่ใช่ตัวเลข (POST มั่ว) -> Django filter pk__in แล้ว ValueError ตอนวาดฟอร์มกลับพร้อม error = 500
    ตัดค่าพวกนั้นทิ้งก่อน ช่องจะว่างแล้วขึ้น error ของฟอร์มตามปกติ"""
    def optgroups(self, name, value, attr=None):
        return super().optgroups(name, [v for v in value if str(v).isdigit()], attr)


class ProductTagAddForm(forms.ModelForm):
    """W5 เพิ่มสินค้าเข้าแท็ก: เลือกบาร์โค้ด หรือค้นหาสินค้าจากชื่อ (เหมือนใบ SO) อย่างใดอย่างหนึ่ง
    เลือกบาร์โค้ด -> JS เติมช่องสินค้าให้, server ใช้สินค้าของบาร์โค้ดเป็นหลัก"""
    barcode = forms.ModelChoiceField(
        queryset=ProductBarcode.objects.select_related('product'), label="บาร์โค้ด", required=False,
        widget=_SafeAutocompleteSelect(CustomerProductContract._meta.get_field('barcode'), admin.site))
    product = forms.ModelChoiceField(
        queryset=Product.objects.all(), label="สินค้า", required=False,
        widget=_SafeAutocompleteSelect(Product.tags.through._meta.get_field('product'), admin.site))

    class Meta:
        model = Product.tags.through
        fields = ('barcode', 'product')

    def clean(self):
        cleaned = super().clean()
        barcode = cleaned.get('barcode')
        if barcode:
            cleaned['product'] = barcode.product
        if not cleaned.get('product'):
            raise forms.ValidationError("เลือกบาร์โค้ดหรือสินค้า")
        self.instance.product = cleaned['product']
        return cleaned


class ProductTagAddFormSet(forms.BaseInlineFormSet):
    def clean(self):
        # เช็คเองก่อน super() — ไม่งั้น validate_unique ของ Django จับซ้ำก่อนแล้วขึ้นข้อความอังกฤษรวมๆ แทน
        seen = set()
        for form in self.forms:
            product = form.cleaned_data.get('product') if form.cleaned_data else None
            if not product or form.cleaned_data.get('DELETE'):
                continue
            # สินค้าเดียวกันซ้ำในตาราง / มีแท็กนี้อยู่แล้ว -> แจ้งที่ช่อง (ไม่ให้ชน unique แล้ว error 500)
            if product.pk in seen:
                form.add_error('product', f"{product} ซ้ำกันในตารางนี้")
            elif self.instance.pk and self.instance.products.filter(pk=product.pk).exists():
                form.add_error('product', f"{product} มีแท็กนี้อยู่แล้ว")
            seen.add(product.pk)
        super().clean()


class ProductTagAddInline(UnfoldTabularInline):
    """เพิ่มสินค้าเข้าแท็ก: มีแต่แถวว่างให้เลือกบาร์โค้ด (เหมือนแถวสินค้าในใบสั่งขาย)
    สินค้าที่มีแท็กอยู่แล้วไม่ใส่ใน formset (แท็กละพันสินค้า = พันฟอร์ม หน้าโหลด/บันทึกช้ามาก)
    -> แสดงเป็นตารางธรรมดาใน ProductTagAdmin.tag_products_table แทน"""
    model = Product.tags.through
    form = ProductTagAddForm
    formset = ProductTagAddFormSet
    fields = ('row_no', 'barcode', 'product', 'get_suppliers', 'get_prices')
    readonly_fields = ('row_no', 'get_suppliers', 'get_prices')
    hide_title = True
    extra = 5
    can_delete = False
    verbose_name = "สินค้า"
    verbose_name_plural = "เพิ่มสินค้าเข้าแท็กนี้ (เลือกบาร์โค้ด หรือค้นหาชื่อสินค้า ในแถวว่าง)"

    def get_queryset(self, request):
        return super().get_queryset(request).none()

    @admin.display(description="#")
    def row_no(self, obj):
        return ''  # เลขลำดับเติมด้วย CSS counter (นับเฉพาะแถวที่เห็น รวมแถวที่กดเพิ่ม)

    # JS เติมบริษัท/ราคา ตอนเลือกสินค้า (/api/product-suppliers/)
    @admin.display(description="บริษัท")
    def get_suppliers(self, obj):
        return mark_safe('<div class="tag-suppliers"></div>')

    @admin.display(description="ราคา")
    def get_prices(self, obj):
        return mark_safe('<div class="tag-prices"></div>')

    class Media:
        css = {'all': ('css/product_tag_inline.css',)}
        # บาร์โค้ด <-> สินค้า เติมกันเอง + ช่อง "จำนวนบรรทัด" ข้างปุ่มเพิ่มแถว — ตัวเดียวกับใบ SO
        js = ('js/product_tag_inline.js', 'js/product_barcode_sync.js', 'js/sales_item_add_count.js')


@admin.register(ProductTag)
class ProductTagAdmin(UnfoldModelAdmin):
    # แสดงชื่อแท็กและตัวอย่างสีในหน้า List
    list_display = ('display_name_with_count', 'color')
    search_fields = ('name',)
    fields = ('name', 'color', 'tag_products_table')
    readonly_fields = ('tag_products_table',)
    inlines = [ProductTagAddInline]

    def get_queryset(self, request):
        # ใช้ annotate นับจำนวนสินค้าที่เชื่อมกับ Tag นี้
        qs = super().get_queryset(request)
        return qs.annotate(product_count=models.Count('products'))

    def display_name_with_count(self, obj):
        # เอาชื่อ Tag มาต่อด้วยจำนวนสินค้า
        return f"{obj.name} ({obj.product_count})"
    display_name_with_count.short_description = "ชื่อแท็ก (จำนวนสินค้า)"

    @admin.display(description="สินค้าในแท็กนี้")
    def tag_products_table(self, obj):
        # ตาราง HTML ธรรมดา 2 query (ไม่ใช่ฟอร์ม) — แท็กที่มีสินค้าเป็นพันก็ยังเร็ว
        # ติ๊ก "เอาออก" แล้วบันทึก = ลบเฉพาะการผูกกับแท็กนี้ (แท็กอื่นของสินค้าไม่เกี่ยว) ดู save_related
        if not obj or not obj.pk:
            return "บันทึกแท็กก่อน แล้วค่อยเพิ่มสินค้า"
        products = list(obj.products.order_by('name').values_list('id', 'name'))
        if not products:
            return "ยังไม่มีสินค้าในแท็กนี้"
        codes = {}
        for pid, code in ProductBarcode.objects.filter(product__tags=obj).values_list('product_id', 'code'):
            codes.setdefault(pid, []).append(code)
        # บริษัท/ราคา: บริษัทละบรรทัด (บรรทัดที่ n ของ 2 คอลัมน์ตรงกัน) ชื่อสั้น + tooltip ชื่อเต็ม
        sups, prices = {}, {}
        for ps in (ProductSupplier.objects.filter(product__tags=obj).select_related('supplier')
                   .order_by('supplier__company_name')):
            name = ps.supplier.company_name
            sups.setdefault(ps.product_id, []).append(
                format_html('<div title="{}">{}</div>', name, supplier_short_name(name)))
            prices.setdefault(ps.product_id, []).append(format_html('<div>{}</div>', ps.price_display))
        dash = mark_safe('<div>—</div>')
        rows = format_html_join('', (
            '<tr class="tag-existing" data-product-id="{}"><td class="tag-no">{}</td><td>{}</td><td>{}</td>'
            '<td class="tag-sup">{}</td><td class="tag-price">{}</td>'
            '<td class="tag-remove"><label><input type="checkbox" name="remove_tag_product" value="{}"> 🗑️</label></td></tr>'),
            ((pid, i, ', '.join(codes.get(pid, [])) or '—', name,
              mark_safe(''.join(sups.get(pid, []))) or dash, mark_safe(''.join(prices.get(pid, []))) or dash, pid)
             for i, (pid, name) in enumerate(products, 1)))
        return format_html(
            '<div class="tag-existing-wrap">'
            '<input type="search" class="tag-existing-search" placeholder="🔍 ค้นหาบาร์โค้ด / ชื่อสินค้า / บริษัท ({} รายการ)">'
            '<div class="tag-existing-scroll"><table class="tag-existing-table">'
            '<thead><tr><th>#</th><th>บาร์โค้ด</th><th>สินค้า</th><th>บริษัท</th><th>ราคา</th><th>เอาออก</th></tr></thead>'
            '<tbody>{}</tbody></table></div>'
            '<div class="tag-existing-hint">ติ๊ก 🗑️ แล้วกดบันทึก = เอาสินค้าออกจากแท็กนี้เท่านั้น (แท็กอื่นของสินค้ายังอยู่)</div></div>',
            len(products), rows)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        remove_ids = [int(x) for x in request.POST.getlist('remove_tag_product') if x.isdigit()]
        if remove_ids:
            # ลบแถวในตารางเชื่อมเฉพาะ (แท็กนี้, สินค้า) — สินค้ายังมีแท็กอื่นครบ
            form.instance.products.remove(*remove_ids)

class PaymentDateForm(forms.Form):
    """A3 ชำระเงิน: ช่องแบบกล่องเหมือนหน้ารับเงิน A1/A2 (วันที่ = date input มีปุ่มปฏิทิน)"""
    bank_account = forms.ModelChoiceField(
        label="สมุดบัญชี",
        queryset=BankAccount.objects.filter(is_active=True).order_by('-is_default', 'name'),
        required=False,
        initial=default_bank_account_id,
        widget=box_select(320),
        help_text="ไม่เลือก = เข้าบัญชีหลัก",
    )
    payment_date = forms.DateField(label="วันที่จ่ายเงิน", initial=timezone.localdate,
                                   widget=forms.DateInput(attrs=BOX_DATE_ATTRS, format='%Y-%m-%d'))


THAI_MONTHS = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']


def thai_month_label(month):
    return f"{THAI_MONTHS[month.month - 1]} {month.year + 543}"


def _deduct_month_choices():
    this_month = datetime.date.today().replace(day=1)
    months = [add_months(this_month, k, 1) for k in range(-12, 7)]
    return [(m.isoformat(), thai_month_label(m)) for m in months]


class DeductMonthForm(forms.Form):
    """A5: รอบเดือนที่จะหัก DC/Rebate ออกจากเงินเข้าของลูกค้า"""
    month = forms.TypedChoiceField(
        label="หักรอบเดือน", choices=_deduct_month_choices, widget=box_select(200),
        coerce=datetime.date.fromisoformat,
        initial=lambda: datetime.date.today().replace(day=1).isoformat(),
        help_text="ยอดจะถูกหักจากเงินเข้าของลูกค้าในเดือนนี้ (ลงวันที่ตาม \"วันกำหนดชำระเงิน\" ของลูกค้า) "
                  "ถ้าลูกค้าจ่ายเดือนนี้ผ่านแฟคตอริ่ง จะหักจากยอดส่วนที่เหลือที่แฟคตอริ่งโอนให้ "
                  "เลือกซ้ำเพื่อย้ายเดือนได้")
    adjustment = forms.DecimalField(
        label="ปรับยอด (+/-)", required=False, max_digits=16, decimal_places=2,
        widget=forms.TextInput(attrs={'placeholder': 'เช่น -1985.04', 'inputmode': 'decimal', 'style': 'width:200px'}),
        help_text="ให้ยอดหักรอบเดือนนี้ตรงกับที่ลูกค้าหักจริง: + = หักเพิ่ม, - = หักน้อยลง "
                  "(ยอดเดียวต่อลูกค้า/เดือน/ประเภท กรอกใหม่ = แทนยอดเดิม, 0 = ลบยอดปรับ, ว่าง = ไม่เปลี่ยน) "
                  "แสดงต่อท้ายรายการ \"ลูกค้าหักจากยอดชำระ\"")

@admin.action(description="🎯 ปิดยอด: กรณีพิเศษ/รับไม่ครบ (SETTLED)")
def settle_income_special(modeladmin, request, queryset):
    if 'apply' in request.POST:
        # ตัดจบสถานะอย่างเดียว ไม่สร้างบันทึกการเงินเพิ่ม
        count = queryset.update(status='Completed', payment_status='SETTLED')
        modeladmin.message_user(request, f"ตัดจบรายการรายรับสำเร็จ {count} รายการ (SETTLED)", messages.SUCCESS)
        return None

    return TemplateResponse(request, "admin/settle_confirmation.html", {
        **modeladmin.admin_site.each_context(request),
        'title': "ยืนยันปิดยอดรายรับกรณีพิเศษ (SETTLED)",
        'queryset': queryset,
        'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        'action_name': 'settle_income_special', # ต้องตรงกับชื่อฟังก์ชัน,
        'mode': 'income'
    })
settle_income_special.short_description = "🎯 ปิดยอดกรณีพิเศษ (SETTLED)"

# ✅ ปุ่มใหม่สำหรับฝั่งรายจ่าย (Purchase)
def settle_purchase_special(modeladmin, request, queryset):
    if 'apply' in request.POST:
        count = queryset.update(status='Completed', payment_status='SETTLED')
        modeladmin.message_user(request, f"ตัดจบรายการรายจ่ายสำเร็จ {count} รายการ (SETTLED)", messages.SUCCESS)
        return None

    return TemplateResponse(request, "admin/settle_confirmation.html", {
        **modeladmin.admin_site.each_context(request),
        'title': "ยืนยันปิดยอดรายจ่ายกรณีพิเศษ (SETTLED)",
        'queryset': queryset,
        'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        'action_name': 'settle_purchase_special'
    })
settle_purchase_special.short_description = "🎯 ปิดยอดกรณีพิเศษ (SETTLED)"

def _settle_purchase_orders(modeladmin, request, queryset):
    """A3 จ่ายเงิน: 1 รายการจ่ายต่อ PO ตามยอดที่กรอก (default = ยอดค้างจ่าย) — เหมือน A1/A2 รับเงินราย IV
    จ่ายรวมได้เฉพาะใบสกุลเงินเดียวกัน — สกุลอื่นที่ไม่ใช่บาทกรอกเรทตอนจ่ายครั้งเดียวใช้ทุกใบ
    (สมุดบัญชีลงบาท = ยอดที่จ่ายของแต่ละใบ x เรทนี้ รวมเป็นรายการเดียว)"""
    pos = list(queryset.select_related('supplier').order_by('order_date', 'id'))
    currencies = sorted({po.currency for po in pos})
    if len(currencies) > 1:
        labels = ', '.join(CURRENCY_LABELS.get(c, c) for c in currencies)
        modeladmin.message_user(
            request, f"❌ จ่ายรวมไม่ได้: ใบที่เลือกมีหลายสกุลเงิน ({labels}) — เลือกเฉพาะใบสกุลเงินเดียวกัน",
            messages.ERROR)
        return None
    currency = currencies[0] if currencies else 'THB'
    label = CURRENCY_LABELS.get(currency, currency)

    form_class = PaymentDateForm
    if currency != 'THB':
        # ต้องกรอกเรทตอนจ่ายใหม่เองทุกครั้ง — ไม่ดึงเรทจากใบสั่งซื้อ/Supplier/การจ่ายครั้งก่อนเด็ดขาด

        class ForeignPaymentForm(PaymentDateForm):
            field_order = ['bank_account', 'exchange_rate', 'payment_date']  # เรทอยู่ก่อนบรรทัดวันที่จ่าย
            exchange_rate = forms.DecimalField(
                label=f"ExRate ตอนจ่าย (บาทต่อ 1 {label})", max_digits=12, decimal_places=4,
                min_value=Decimal('0.0001'),
                widget=forms.NumberInput(attrs={'class': ' '.join(INPUT_CLASSES), 'step': '0.0001',
                                                'style': 'max-width:220px;'}),
                help_text="กรอกเรทจริงตอนจ่าย — สมุดบัญชีลงเป็นบาท = ยอดที่จ่าย x เรทนี้")

            def clean_exchange_rate(self):
                rate = self.cleaned_data['exchange_rate']
                if rate == 1:
                    raise forms.ValidationError(f"กรุณากรอกเรทจริงของ {label}")
                return rate
        form_class = ForeignPaymentForm

    rows, skipped = [], []
    for po in pos:
        # ปัดเป็น 2 ตำแหน่ง ไม่งั้นเศษ VAT (เช่น 107.0749) ทำให้ยอดที่บันทึกได้ (107.07) ไม่ครบ สถานะค้างที่ Partial
        po.grand_total_money = round_money(po.grand_total)
        po.outstanding = round_money(po.balance_due)
        if po.payment_status == 'SETTLED':
            skipped.append((po, "ปิดยอดกรณีพิเศษแล้ว"))
        elif po.outstanding <= 0:
            skipped.append((po, "จ่ายครบแล้ว"))
        else:
            rows.append(po)

    form = form_class(request.POST if 'apply' in request.POST else None)
    amount_errors = _read_amount_inputs(request, rows)
    if 'apply' in request.POST and form.is_valid() and not amount_errors:
        to_pay = [po for po in rows if po.receive_amount > 0]
        if not to_pay:
            modeladmin.message_user(request, "ไม่มีใบที่ต้องจ่ายเงิน", messages.WARNING)
            return None
        pay_date = form.cleaned_data['payment_date']
        bank_account = form.cleaned_data['bank_account']
        pay_rate = form.cleaned_data.get('exchange_rate')  # None = บาท
        # จ่ายหลายใบพร้อมกัน = เงินก้อนเดียว -> สมุดบัญชีลงยอดรวมรายการเดียว (กดยอดเงินใน M2 ดูว่ามาจากใบไหน)
        batch_ref = uuid.uuid4().hex[:16] if len(to_pay) > 1 else ''
        with transaction.atomic():
            for po in to_pay:
                # สถานะการเงิน (จ่ายครบ/จ่ายบางส่วน) signal คำนวณให้เองจากยอดจ่ายเทียบยอดสุทธิ
                PurchasePaymentLog.objects.create(
                    purchase_order=po, amount=po.receive_amount, payment_date=pay_date, notes="Auto Settle",
                    bank_account=bank_account, user=request.user, batch_ref=batch_ref, exchange_rate=pay_rate)
        total = sum((po.receive_amount for po in to_pay), Decimal(0))
        msg = f"✅ บันทึกจ่ายเงิน {len(to_pay)} ใบ รวม {total:,.2f} {label}"
        if pay_rate:
            msg += f" (ExRate {pay_rate} = {round_money(total * pay_rate):,.2f} บาท)"
        not_paid = len(skipped) + len(rows) - len(to_pay)
        if not_paid:
            msg += f" (ข้าม {not_paid} ใบ)"
        modeladmin.message_user(request, msg, messages.SUCCESS)
        return None

    return TemplateResponse(request, 'admin/stocks/financereport/pay_purchase.html', {
        **modeladmin.admin_site.each_context(request),
        'title': "จ่ายเงินตามยอดค้าง", 'opts': modeladmin.model._meta, 'form': form, 'media': form.media,
        'rows': rows, 'skipped': skipped, 'amount_errors': amount_errors,
        'currency_label': label, 'is_foreign': currency != 'THB',
        'total_grand': sum((po.grand_total_money for po in rows), Decimal(0)),
        'total_outstanding': sum((po.outstanding for po in rows), Decimal(0)),
        'total': sum((po.receive_amount for po in rows if not po.amount_error), Decimal(0)),
        'selected_ids': [po.pk for po in pos],
        'action_name': 'settle_and_close_orders', 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
    })




class PaymentDateRangeFilter(DjangoDateRangeFilter):
    """A3/A4: ช่วงวันที่จ่าย/รับเงิน (ตารางลูก) — กรองด้วย pk__in ไม่ join ตรง
    (หน้า A4 รวมยอดรับเงินด้วย annotate อยู่แล้ว join ซ้ำจะทำให้ยอดเบิ้ล)"""

    def queryset(self, request, queryset):
        if not self.used_parameters:
            return queryset
        matched = super().queryset(request, queryset.model._default_manager.all())
        if matched is None:
            return None
        return queryset.filter(pk__in=matched.values('pk'))


def payment_account_filter(relation, label):
    """A3/A4: กรองตามสมุดบัญชีที่จ่าย/รับเงิน (มีรายการจ่าย/รับเข้าบัญชีนั้นอย่างน้อย 1 รายการ)"""
    class PaymentAccountFilter(admin.SimpleListFilter):
        title = label
        parameter_name = 'pay_account'

        def lookups(self, request, model_admin):
            return [(str(a.pk), f"{a.name} (หลัก)" if a.is_default else a.name)
                    for a in BankAccount.objects.order_by('-is_default', 'name')]

        def queryset(self, request, queryset):
            value = self.value() or ''
            if not value.isdigit():
                return queryset
            matched = queryset.model._default_manager.filter(**{f'{relation}__bank_account_id': int(value)})
            return queryset.filter(pk__in=matched.values('pk'))

    return PaymentAccountFilter


@admin.register(FinanceReport)
class FinanceReportAdmin(ColumnTotalsMixin, ExportToExcelMixin, DocumentLockMixin, UnfoldModelAdmin):
    # หน้ารวม: ดูง่ายๆ ว่าใบไหนค้างจ่าย
    search_fields = ('po_number', 'supplier__company_name')
    actions = ['settle_and_close_orders', settle_purchase_special, 'export_to_excel']

    # ชื่อ action เดิม (settle_and_close_orders) แต่ A3 จ่ายตามยอดที่กรอก ไม่ใช่ปิดยอดเต็มเสมอ — ปิดยอดกรณีพิเศษแยก action
    @admin.action(description="💰 ชำระเงิน (Payment)")
    def settle_and_close_orders(self, request, queryset):
        return _settle_purchase_orders(self, request, queryset)


    # จัดหน้าตาฟอร์ม
    # ✅ 1. เปลี่ยน list_display ให้โชว์ Payment Status แทน
    list_display = ('po_number', 'get_invoice_no_supplier', 'get_supplier_truncated', 'get_grand_total_list', 'get_balance_due_list', 'payment_status')
    # ✅ 2. ตัวกรอง ก็ต้องกรองตามการจ่ายเงิน
    list_filter = (
        ('order_date', DjangoDateRangeFilter),
        ('payment_status', MultipleChoicesDropdownFilter),
        ('supplier', AutocompleteSelectMultipleFilter),
        ('items__product__tags', PurchaseOrderTagsFilter),
        ('payment_logs__payment_date', PaymentDateRangeFilter),
        payment_account_filter('payment_logs', "บัญชีที่จ่ายเงิน"),
    )
    list_filter_submit = True
    # ✅ 3. ในหน้า Detail ก็เปลี่ยน fields
    fieldsets = (
        ('📊 สรุปยอดเงิน', {
            'fields': (
                ('get_total_items_display', 'get_subtotal_display'), 
                ('vat_percent', 'get_vat_amount_display'), 
                ('get_grand_total_display', 'get_total_paid_display', 'get_balance_due_display')
            ),
            'classes': ('wide',), 
        }),
        ('📝 ข้อมูลเอกสาร', {
            'fields': ('po_number', ('invoice_no_supplier', 'currency', 'exchange_rate'), 'supplier', 'order_date',
                       'status', 'payment_status')
        }),
    )

    readonly_fields = (
        'po_number', 'supplier', 'order_date', 'currency', 'exchange_rate',
        'get_total_items_display', 'get_subtotal_display',
        'get_vat_amount_display', 'get_grand_total_display',
        'get_total_paid_display', 'get_balance_due_display',
        'status', 'payment_status'
    )

    inlines = [PurchaseItemReadOnlyInline, PurchasePaymentInline]

    def get_invoice_no_supplier(self, obj):
        val = obj.invoice_no_supplier or '-'
        return format_html('<span style="font-size:12px;color:#555;">{}</span>', val)
    get_invoice_no_supplier.short_description = "Invoice ผู้ขาย"

    def get_supplier_truncated(self, obj):
        name = str(obj.supplier) if obj.supplier else '-'
        return format_html(
            '<span style="display:inline-block;max-width:140px;overflow:hidden;'
            'text-overflow:ellipsis;white-space:nowrap;" title="{}">{}</span>',
            name, name
        )
    get_supplier_truncated.short_description = "Supplier"

    def save_formset(self, request, form, formset, change):
        # 1. บันทึกข้อมูลที่กรอกในตารางก่อน
        formset.save()
    
        # 2. ดึงใบสั่งซื้อใบนี้ออกมา
        obj = formset.instance
    
        # 3. เช็คว่าถ้าเป็นการเซฟตาราง "บันทึกการจ่ายเงิน" ให้คำนวณสถานะใหม่
        if formset.model == PurchasePaymentLog:
            from django.db.models import Sum
        
        # ✅ ท่าไม้ตาย: ไม่ต้องง้อ _set แต่สั่งไปที่ Model PurchasePaymentLog โดยตรงเลย
        # กรองเอาเฉพาะรายการที่ฟิลด์ 'order' ตรงกับใบนี้
            paid_data = PurchasePaymentLog.objects.filter(purchase_order=obj).aggregate(Sum('amount'))
            paid = paid_data['amount__sum'] or 0
        
            # ยอดสุทธิที่ต้องจ่าย
            total = round_money(obj.grand_total)

            update_fields = ['payment_status']
            if paid <= 0:
                obj.payment_status = 'Unpaid'
            elif paid < total:
                obj.payment_status = 'Partial'
            else:
                obj.payment_status = 'Paid'
                latest = PurchasePaymentLog.objects.filter(purchase_order=obj).order_by('-payment_date').first()
                if latest and not obj.paid_date:
                    obj.paid_date = latest.payment_date
                    update_fields.append('paid_date')

            obj.save(update_fields=update_fields)
    
    def get_total_items_display(self, obj):
        return f"{sum(i.quantity_ordered for i in obj.items.all()):,}"
    get_total_items_display.short_description = "📦 รวมจำนวนสินค้า"

    def get_subtotal_display(self, obj):
        # ✅ แก้ไข: จัดรูปแบบตัวเลขก่อนส่งเข้า HTML
        return format_html('<span style="font-size:14px;">{}</span>', f"{obj.total_items_price:,.2f}{_cur(obj)}")
    get_subtotal_display.short_description = "💵 ราคารวม (ก่อน VAT)"

    def get_vat_amount_display(self, obj):
        return f"{obj.vat_amount:,.2f}{_cur(obj)}"
    get_vat_amount_display.short_description = "ภาษีมูลค่าเพิ่ม (VAT)"

    def get_grand_total_display(self, obj):
        # ✅ แก้ไข: จัดรูปแบบตัวเลขก่อนส่งเข้า HTML
        return format_html('<b style="color:#007bff;">{}</b>', f"{obj.grand_total:,.2f}{_cur(obj)}")
    get_grand_total_display.short_description = "💰 ยอดสุทธิ"

    def get_total_paid_display(self, obj):
        # ✅ แก้ไข
        return format_html('<b style="color:#28a745;">{}</b>', f"{obj.total_paid:,.2f}{_cur(obj)}")
    get_total_paid_display.short_description = "✅ จ่ายแล้ว"

    def get_balance_due_display(self, obj):
        # ✅ แก้ไข
        balance = obj.balance_due
        color = "red" if balance > 0 else "green"
        text = f"{balance:,.2f}{_cur(obj)}"
        return format_html('<b style="color:{};">{}</b>', color, text)
    

    def get_queryset(self, request):
        from django.db.models import Sum, F, ExpressionWrapper, DecimalField as DField
        # รวมยอดด้วย subquery แยกตาราง — Sum ผ่าน join 2 ตาราง (สินค้า x รายการจ่าย) ทำให้ยอดคูณกัน
        items = (PurchaseItem.objects.filter(purchase_order=OuterRef('pk')).order_by().values('purchase_order')
                 .annotate(t=Sum(ExpressionWrapper(F('quantity_ordered') * F('unit_price'), output_field=DField())))
                 .values('t')[:1])
        paid = (PurchasePaymentLog.objects.filter(purchase_order=OuterRef('pk')).order_by().values('purchase_order')
                .annotate(t=Sum('amount')).values('t')[:1])
        return super().get_queryset(request).select_related('supplier').annotate(
            _total_items_price=Subquery(items, output_field=DField()),
            _total_paid=Subquery(paid, output_field=DField()),
        )

    # --- List Display Functions (หน้ารวม) ---
    def get_grand_total_list(self, obj):
        subtotal = getattr(obj, '_total_items_price', None) or 0
        vat_p = obj.vat_percent or 0
        total = subtotal + (subtotal * vat_p / 100)
        # data-sum + data-cur = ยอดและสกุลของใบ ให้กล่องสรุปยอดรวมรายการที่ติ๊กแยกตามสกุลเงิน (ไม่บวกข้ามสกุล)
        return format_html('<span data-sum="{}" data-cur="{}">{}</span>', round_money(total), _cur_label(obj),
                           f"{total:,.2f}{_cur(obj)}")
    get_grand_total_list.short_description = "💰 ยอดสุทธิ"

    def get_balance_due_list(self, obj):
        subtotal = getattr(obj, '_total_items_price', None) or 0
        vat_p = obj.vat_percent or 0
        grand_total = subtotal + (subtotal * vat_p / 100)
        paid = getattr(obj, '_total_paid', None) or 0
        bal = round_money(grand_total - paid)
        if bal <= 0:
            return format_html('<span data-sum="0" data-cur="{}" style="color:green; font-weight:bold;">{}</span>',
                               _cur_label(obj), "0.00")
        # ต่อท้ายด้วย % ที่ยังค้างจ่ายเทียบกับยอดสุทธิ เช่น ค้าง 70,000 จาก 100,000 → -70,000.00(70%)
        pct = f"({bal / grand_total * 100:.0f}%)" if grand_total > 0 else ""
        return format_html('<span data-sum="{}" data-cur="{}" style="color:red; font-weight:bold;">-{}{}{}</span>',
                           -bal, _cur_label(obj), f"{bal:,.2f}", _cur(obj), pct)
    get_balance_due_list.short_description = "ค้างจ่าย"

    def fast_column_totals(self, queryset, fields):
        # กล่องสรุปยอด: แยกตามสกุลเงินของใบ {บาท: .., RMB: ..} — ไม่บวกข้ามสกุล
        totals = {'get_grand_total_list': {}, 'get_balance_due_list': {}}
        rows = self.model.objects.filter(pk__in=queryset.values('pk'))
        for obj in self.get_queryset(self._totals_request).filter(pk__in=rows.values('pk')):
            label = _cur_label(obj)
            subtotal = obj._total_items_price or 0
            grand = round_money(subtotal + subtotal * (obj.vat_percent or 0) / 100)
            totals['get_grand_total_list'][label] = totals['get_grand_total_list'].get(label, Decimal(0)) + grand
            bal = round_money(grand - (obj._total_paid or 0))
            due = totals['get_balance_due_list'].setdefault(label, Decimal(0))
            if bal > 0:  # ค้างจ่ายแสดงเป็นค่าติดลบ (เหมือนในตาราง)
                totals['get_balance_due_list'][label] = due - bal
        order = [label for _, label in CURRENCY_CHOICES]  # บาท, RMB, USD
        return {f: {k: v[k] for k in sorted(v, key=order.index)} for f, v in totals.items() if f in fields}

    def get_changelist_instance(self, request):
        self._totals_request = request
        return super().get_changelist_instance(request)

    class Media:
        js = ('js/admin_sum_selected.js',)
        css = {'all': ('css/po_currency_row.css',)}

# 2. หน้า Admin ของ Income Report
@admin.register(IncomeReport)
class IncomeReportAdmin(ColumnTotalsMixin, ExportToExcelMixin, DocumentLockMixin, UnfoldModelAdmin):
    # ✅ ปรับ list_display ให้เอาตัวที่มีสีมาโชว์เลย จะได้ดูง่ายๆ
    list_display = ('get_iv_numbers', 'so_number', 'get_po_no_customer', 'get_customer_truncated', 'get_grand_total_display', 'get_balance_due_display', 'payment_status')
    list_filter = (
        ('order_date', DjangoDateRangeFilter),
        ('payment_status', MultipleChoicesDropdownFilter),
        ('status', MultipleChoicesDropdownFilter),
        ('customer', AutocompleteSelectMultipleFilter),
        ('items__product__tags', SalesOrderTagsFilter),
        ('payments__payment_date', PaymentDateRangeFilter),
        payment_account_filter('payments', "บัญชีที่รับเงิน"),
    )
    list_filter_submit = True
    search_fields = ('so_number', 'customer__company_name', 'receipts__receipt_number')
    actions = [settle_income_special, sell_factoring, 'export_to_excel']

    @admin.display(description="ใบส่งสินค้า")
    def get_iv_numbers(self, obj):
        # IV ที่ยังไม่ยกเลิกของ SO (prefetch ใน get_queryset) — หลายใบขึ้นบรรทัดละใบ
        ivs = [r.receipt_number for r in obj.receipts.all() if not r.is_cancelled and r.receipt_number]
        return format_html_join(mark_safe('<br>'), '{}', ((n,) for n in ivs)) if ivs else '-'

    def get_queryset(self, request):
        from django.db.models import Sum, F, ExpressionWrapper, DecimalField as DField, Q
        # รวมยอดด้วย subquery แยกตาราง — Sum ผ่าน join 2 ตาราง (สินค้า x รายการรับเงิน) ทำให้ยอดคูณกัน
        # (เช่น SO ขายแฟคตอริ่งมีรับเงิน 2 แถว -> ยอดสุทธิ 2 เท่า, รับแล้ว x จำนวนรายการสินค้า)
        items = (SalesItem.objects.filter(sales_order=OuterRef('pk')).order_by().values('sales_order')
                 .annotate(t=Sum(ExpressionWrapper(F('quantity_ordered') * F('sale_price'), output_field=DField())))
                 .values('t')[:1])
        paid = (SalesPayment.objects.filter(order=OuterRef('pk'), amount__gt=0).order_by().values('order')
                .annotate(t=Sum('amount')).values('t')[:1])
        from django.db.models import Prefetch
        return super().get_queryset(request).select_related('customer').prefetch_related(
            Prefetch('receipts', queryset=SalesReceipt.objects.order_by('shipped_date', 'id')
                     .only('id', 'sales_order_id', 'receipt_number', 'is_cancelled', 'shipped_date'))).annotate(
            _total_items_price=Subquery(items, output_field=DField()),
            _total_paid=Subquery(paid, output_field=DField()),
            _credited=Coalesce(Subquery(
                CreditNote.objects.filter(sales_order=OuterRef('pk')).order_by()
                .values('sales_order').annotate(t=Sum('grand_total')).values('t')[:1]
            ), Value(Decimal('0')), output_field=DField()),
        )

    @admin.display(description="ค้างรับ")
    def get_balance_due_display(self, obj):
        subtotal = getattr(obj, '_total_items_price', None)
        if subtotal is None:
            subtotal = getattr(obj, 'total_items_price', 0) or 0
        else:
            subtotal = subtotal or 0

        paid = getattr(obj, '_total_paid', None)
        if paid is None:
            paid = self.get_revenue_only_paid(obj)
        else:
            paid = paid or 0

        vat_p = obj.vat_percent or 0
        grand_total = subtotal + (subtotal * vat_p / 100)
        credited = getattr(obj, '_credited', None)
        if credited is None:
            credited = obj.credited_total
        # ยอดที่ต้องเก็บจริง = ยอดสุทธิ - ใบลดหนี้ (ใช้เป็นฐานของ % ค้างรับด้วย)
        grand_total -= credited
        balance = round_money(grand_total - paid)

        color = "red" if balance > 0 else "green"
        formatted_balance = f"{float(balance):,.2f}"
        # ต่อท้ายด้วย % ที่ยังค้างรับเทียบกับยอดสุทธิ เช่น 70,000.00(70%)
        if balance > 0 and grand_total > 0:
            formatted_balance += f"({balance / grand_total * 100:.0f}%)"
        return format_html('<b style="color:{};">{}</b>', color, formatted_balance)
    get_balance_due_display.short_description = "ค้างรับ"


    fieldsets = (
        ('📊 สรุปยอดเงิน (Income Summary)', {
            'fields': (
                ('get_total_items_display', 'get_subtotal_display'), 
                ('get_vat_percent_display','get_vat_amount_display'), 
                ('get_grand_total_display', 'get_total_paid_display', 'get_balance_due_display')
            ),
        }),
        ('📝 ข้อมูลเอกสาร', {
            'fields': ('so_number', 'po_no_customer', 'customer', 'order_date', 'status', 'payment_status')
        }),
    )

    readonly_fields = (
        'so_number', 'customer', 'order_date', 'status', 'payment_status',
        'get_total_items_display', 'get_subtotal_display', 'get_vat_percent_display',
        'get_vat_amount_display', 'get_grand_total_display',
        'get_total_paid_display', 'get_balance_due_display'
    )

    inlines = [SalesItemReadOnlyInline, SalesPaymentInline]

    def get_po_no_customer(self, obj):
        val = obj.po_no_customer or '-'
        return format_html('<span style="font-size:12px;color:#555;">{}</span>', val)
    get_po_no_customer.short_description = "PO ลูกค้า"

    def get_customer_truncated(self, obj):
        name = str(obj.customer) if obj.customer else '-'
        return format_html(
            '<span style="display:inline-block;max-width:140px;overflow:hidden;'
            'text-overflow:ellipsis;white-space:nowrap;" title="{}">{}</span>',
            name, name
        )
    get_customer_truncated.short_description = "Customer"

    # --- Methods ที่ปรับปรุงใหม่ (ใช้ได้ทั้ง List และ Detail) ---
    def save_formset(self, request, form, formset, change):
        # 1. เซฟรายการรับเงิน
        formset.save()
        
        # 2. คำนวณสถานะ
        obj = formset.instance
        if obj.payment_status != 'SETTLED':
            obj.update_payment_status()  # รวมกรณีขายแฟคตอริ่งแล้ว (ส่วนที่เหลือยังไม่เข้า)

    def get_total_items_display(self, obj):
        # ใช้ Sum จาก django.db.models (ซึ่งในไฟล์ admin ของเปรมยังไม่ได้ import ไว้ด้านบน)
        from django.db.models import Sum
        
        # ดึงจาก related_name='items' ที่ตั้งไว้ใน SalesItem
        result = obj.items.aggregate(total_qty=Sum('quantity_ordered'))
        total = result['total_qty'] or 0
        
        if total > 0:
            return f"{total:,} ชิ้น"
        return "0 ชิ้น"
    
    # ✅ จุดที่ 3: ชื่อตรงนี้ก็ต้องตรงกัน
    get_total_items_display.short_description = "📦 รวมจำนวนสินค้า"

    def get_subtotal_display(self, obj):
        # ✅ จัดรูปแบบด้วย f-string ให้เสร็จก่อน แล้วค่อยส่งเข้า format_html
        value = f"{obj.total_items_price:,.2f}"
        return format_html('<span style="font-size:14px;">{}</span>', value)
    get_subtotal_display.short_description = "💵 ก่อน VAT"

    # 1. ฟังก์ชันดึง % VAT มาโชว์ (อ่านอย่างเดียว)
    def get_vat_percent_display(self, obj):
        return f"{obj.vat_percent}%"
    get_vat_percent_display.short_description = "อัตราภาษี (%)"

    # 2. ฟังก์ชันคำนวณยอดเงิน VAT (ดึงค่าจากแม่มาคำนวณ)
    def get_vat_amount_display(self, obj):
        # คำนวณ: (ราคาก่อน VAT * % VAT) / 100
        subtotal = getattr(obj, 'total_items_price', 0) # สมมติว่าเปรมมี property นี้ใน SalesOrder
        vat_p = obj.vat_percent or 0
        vat_amt = (subtotal * vat_p) / 100
        return f"{vat_amt:,.2f}"
    get_vat_amount_display.short_description = "ภาษีมูลค่าเพิ่ม (VAT)"

    def get_grand_total_display(self, obj):
        subtotal = getattr(obj, '_total_items_price', None)
        if subtotal is None:
            subtotal = getattr(obj, 'total_items_price', 0) or 0
        else:
            subtotal = subtotal or 0
        vat_p = obj.vat_percent or 0
        total = subtotal + ((subtotal * vat_p) / 100)
        formatted_total = f"{total:,.2f}"
        return format_html('<b style="color:#007bff;">{}</b>', formatted_total)
    get_grand_total_display.short_description = "💰 ยอดสุทธิ"

    # 🎯 1. ฟังก์ชันช่วยคำนวณยอดรับ (เฉพาะยอดบวก) เพื่อไม่ให้ค่าใช้จ่ายมาดึงยอด Paid ลง
    def get_revenue_only_paid(self, obj):
        from django.db.models import Sum
        # ✅ ใช้ .payments เพราะเป็น related_name ที่เปรมตั้งไว้
        total = obj.payments.filter(amount__gt=0).aggregate(Sum('amount'))['amount__sum'] or 0
        return total

    # 🎯 2. แก้ไขการแสดงผลยอดรับเงิน
    def get_total_paid_display(self, obj):
        # เปลี่ยนจาก obj.total_paid มาใช้ฟังก์ชันใหม่ที่เราสร้าง
        paid_amount = self.get_revenue_only_paid(obj)
        value = f"{paid_amount:,.2f}"
        return format_html('<b style="color:#28a745;">{}</b>', value)
    get_total_paid_display.short_description = "✅ รับแล้ว"

    # 🎯 3. แก้ไขการคำนวณยอดคงค้าง (Balance Due)
    def calculate_balance_due(self, obj):
        subtotal = getattr(obj, 'total_items_price', 0) or 0
        vat_p = getattr(obj, 'vat_percent', 0) or 0
        # ยอดรวมภาษี (Grand Total)
        grand_total = subtotal + (subtotal * vat_p / 100)
        
        # หักเฉพาะยอดที่รับเงินมาจริง (ยอดบวก) ไม่เอา DC/Rebate มาลบซ้ำที่นี่
        paid = self.get_revenue_only_paid(obj)
        
        return grand_total - paid

    # 🎯 4. (แถม) ฟังก์ชันดูยอดที่โดนหักไป (DC + Rebate) เพื่อความโปร่งใส
    def get_total_deductions_display(self, obj):
        from django.db.models import Sum
        # ✅ ใช้ .payments และกรองเฉพาะยอดติดลบ (DC/Rebate)
        total = obj.payments.filter(amount__lt=0).aggregate(Sum('amount'))['amount__sum'] or 0
        return format_html('<span style="color:#6c757d;">{:,.2f}</span>', total)
    get_total_deductions_display.short_description = "➖ ยอดหักสะสม"

    class Media:
        js = ('js/admin_sum_selected.js',) # เรียกไฟล์ JS มาใช้งาน

#@admin.register(ShipmentPaymentReport)
class ShipmentPaymentReportAdmin(UnfoldModelAdmin):
    # ✅ โชว์มูลค่าที่ส่ง และวันที่จะได้รับเงินของยอดนั้นๆ
    list_display = ['payment_due_date', 'get_so_number', 'get_customer', 'quantity_shipped', 'get_shipment_value_display', 'get_dc_display','get_rebate_display', 'get_total_with_vat_display']
    search_fields = ['sales_order__so_number', 'sales_order__customer__company_name']
    list_filter = ['payment_due_date', 'sales_order__customer']
    list_filter_submit = True
    ordering = ['payment_due_date']

    actions = ['calculate_selected_totals']
    
    list_display = [
        'payment_due_date', 'get_so_number', 'get_customer', 
        'quantity_shipped', 'get_shipment_value_display', 
        'get_dc_display', 'get_rebate_display', 'get_total_with_vat_display'
    ]

    # --- 🧮 ฟังก์ชันคำนวณยอดรวมสำหรับรายการที่เลือก ---
    @admin.action(description="📝 สรุปยอดรวมรายการที่เลือก")
    def calculate_selected_totals(self, request, queryset):
        # 1. สั่งให้ฐานข้อมูลคำนวณ Sum ทุกคอลัมน์พร้อมกัน
        totals = queryset.aggregate(
            total_qty=Sum('quantity_shipped'),
            total_value=Sum('shipment_value'),
            total_dc=Sum('dc_amount'),
            total_rebate=Sum('rebate_amount'),
        )

        # 2. คำนวณยอดสุทธิ (คิด VAT 7%)
        net_before_vat = (totals['total_value'] or 0) - (totals['total_dc'] or 0) - (totals['total_rebate'] or 0)
        total_with_vat = float(net_before_vat) * 1.07 # หรือใช้ logic VAT จาก SO ของเปรม

        # 3. สร้างข้อความสรุป
        summary_message = (
            f"📊 สรุปยอดรวม {queryset.count()} รายการที่เลือก:  |  "
            f"📦 จำนวนรวม: {totals['total_qty'] or 0:,} ชิ้น  |  "
            f"💰 ยอดรวมสินค้า: {totals['total_value'] or 0:,.2f} บาท  |  "
            f"🔻 หัก DC: {totals['total_dc'] or 0:,.2f} บาท  |  "
            f"🔻 หัก Rebate: {totals['total_rebate'] or 0:,.2f} บาท  |  "
            f"✅ ยอดรับสุทธิ (รวม VAT): {total_with_vat:,.2f} บาท"
        )

        # 4. ส่งข้อความไปโชว์ที่หน้าจอ
        self.message_user(request, summary_message, messages.SUCCESS)

    def get_dc_display(self, obj):
        # โชว์ตัวเลขคลีนๆ มีคอมม่าและทศนิยม 2 ตำแหน่ง
        return f"{obj.dc_amount:,.2f}"
    get_dc_display.short_description = "หัก DC"
    get_dc_display.admin_order_field = 'dc_amount'

    def get_rebate_display(self, obj):
        # โชว์ตัวเลขคลีนๆ มีคอมม่าและทศนิยม 2 ตำแหน่ง
        return f"{obj.rebate_amount:,.2f}"
    get_rebate_display.short_description = "หัก Rebate"
    get_rebate_display.admin_order_field = 'rebate_amount'

    def get_so_number(self, obj):
        return obj.sales_order.so_number
    get_so_number.short_description = "เลขที่ SO"
    get_so_number.admin_order_field = 'sales_order__so_number' # ทำให้กดเรียงลำดับได้ด้วยค่ะ

    def get_customer(self, obj):
        # ดึงชื่อลูกค้าจาก SalesOrder -> Customer
        return obj.sales_order.customer.company_name
    get_customer.short_description = 'ลูกค้า' # ชื่อหัวตาราง
    get_customer.admin_order_field = 'sales_order__customer__company_name'

    def get_shipment_value_display(self, obj):
        return f"{obj.shipment_value:,.2f}"
    get_shipment_value_display.short_description = 'มูลค่าสินค้า (ก่อน VAT)'

    def get_total_with_vat_display(self, obj):
        # ดึงค่าจาก property ใน model มาโชว์
        return f"{obj.total_with_vat:,.2f}"
    get_total_with_vat_display.short_description = 'ยอดรวมสุทธิ (รวม VAT)'

    def has_add_permission(self, request):
        return False
    

class CustomerProductContractInline(UnfoldTabularInline):
    model = CustomerProductContract
    autocomplete_fields = ['barcode']
    extra = 3
    fields = ['barcode', 'product', 'barcode_unit_info', 'contract_price', 'dc_percent', 'rebate_percent']
    readonly_fields = ['product', 'barcode_unit_info']
    validate_min = False

    # 🎯 บังคับ step ให้ตรงกับ decimal_places ของแต่ละ field (ไม่งั้น widget default ของ Unfold
    # เติมทศนิยมเกิน เช่น พิมพ์ 9.13 กลายเป็น 9.130 แล้วชน validation "ทศนิยมไม่เกิน N ตำแหน่ง")
    # contract_price รับ 4 ตำแหน่ง ส่วนเปอร์เซ็นต์ยังคง 2 ตำแหน่งเหมือนเดิม
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'contract_price':
            kwargs['widget'] = forms.NumberInput(attrs={'step': '0.0001'})
        elif isinstance(db_field, models.DecimalField):
            kwargs['widget'] = forms.NumberInput(attrs={'step': '0.01'})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request, obj, **kwargs)
        customer_obj = obj  # Customer instance

        class FormsetWithDupCheck(formset):
            def clean(self):
                super().clean()
                seen_barcodes = set()
                for form in self.forms:
                    if not form.cleaned_data or form.cleaned_data.get('DELETE'):
                        continue
                    barcode = form.cleaned_data.get('barcode')
                    if not barcode:
                        continue
                    # ซ้ำใน inline เดียวกัน
                    if barcode.pk in seen_barcodes:
                        form.add_error('barcode', f'บาร์โค้ด {barcode.code} ซ้ำกันในตารางนี้')
                    seen_barcodes.add(barcode.pk)
                    # ซ้ำกับ DB (customer อื่นหรือ record อื่น)
                    instance_pk = form.instance.pk
                    qs = CustomerProductContract.objects.filter(
                        customer=customer_obj, barcode=barcode
                    )
                    if instance_pk:
                        qs = qs.exclude(pk=instance_pk)
                    if qs.exists():
                        form.add_error('barcode', f'ลูกค้านี้มีราคาสัญญาของ {barcode.code} อยู่แล้ว')

        return FormsetWithDupCheck

    def barcode_unit_info(self, obj):
        if obj and obj.barcode_id:
            b = obj.barcode
            unit = b.unit_name or 'ชิ้น'
            factor = b.conversion_factor or 1
            return format_html('<span style="color:#6b7280;font-size:12px;">{} ({} ชิ้น/หน่วย)</span>', unit, factor)
        return '-'
    barcode_unit_info.short_description = 'หน่วย'

    class Media:
        css = {'all': ('css/contract_admin.css',)}
        js = ('js/contract_barcode_autofill.js',)

@admin.register(Customer)
class CustomerAdmin(DetailedHistoryMixin, DocumentLockMixin, UnfoldModelAdmin):
    list_display = ('company_name', 'contact_person', 'phone', 'tax_id')
    search_fields = ('company_name', 'contact_person', 'phone', 'tax_id', 'buyer_code')
    inlines = [CustomerProductContractInline]
    # แสดงช่องตามรอบวางบิลที่เลือก (Alpine.js ของ Unfold — เปลี่ยน dropdown แล้วช่องขึ้น/ซ่อนทันที)
    conditional_fields = {
        'payment_day_2': "billing_cycle == 'HALF_MONTH'",
        'billing_ranges': "billing_cycle == 'CUSTOM'",
    }

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # แก้เครดิต/วันกำหนดชำระ -> ระบบคำนวณวันครบกำหนดของ IV ที่ยังค้างใหม่ให้ (signal ใน models)
        n = getattr(obj, '_due_dates_recomputed', 0)
        if n:
            self.message_user(request, f"คำนวณวันครบกำหนดใหม่ให้ IV ที่ยังค้าง (ยังไม่ขายแฟคตอริ่ง) {n} ใบ",
                              messages.INFO)

# --- 3. ส่วนหน้าจัดการสัญญาโดยเฉพาะ (T2. ราคาสัญญา&DC/Rebate) ---
@admin.register(CustomerProductContract)
class CustomerProductContractAdmin(DetailedHistoryMixin, DocumentLockMixin, UnfoldModelAdmin):
    list_display = ['customer', 'barcode_display', 'product', 'contract_price', 'dc_percent', 'rebate_percent', 'display_product_tags']
    readonly_fields = ['display_product_tags', 'product', 'barcode_unit_detail']
    # ไม่ใช้ list_editable → ไม่มี spinner, คอลัมน์แคบลง
    list_filter = [
        ('customer', AutocompleteSelectMultipleFilter),
        ('product__tags', AutocompleteSelectMultipleFilter),
    ]
    list_filter_submit = True
    fields = ['customer', 'barcode', 'product', 'barcode_unit_detail', 'display_product_tags', 'contract_price', 'dc_percent', 'rebate_percent']

    # contract_price รับทศนิยม 4 ตำแหน่ง ส่วนเปอร์เซ็นต์ยังคง 2 ตำแหน่งเหมือนเดิม
    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'contract_price':
            kwargs['widget'] = forms.NumberInput(attrs={'step': '0.0001'})
        elif isinstance(db_field, models.DecimalField):
            kwargs['widget'] = forms.NumberInput(attrs={'step': '0.01'})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    search_fields = [
        'customer__company_name',
        'product__name',
        'barcode__code',
        'product__barcodes__code',
        'product__tags__name',
    ]
    autocomplete_fields = ['customer', 'barcode', 'product_tag_link']

    def save_model(self, request, obj, form, change):
        # auto-set product จาก barcode
        if obj.barcode_id and obj.barcode:
            obj.product = obj.barcode.product
        super().save_model(request, obj, form, change)

    def barcode_display(self, obj):
        return obj.barcode.code if obj.barcode else '-'
    barcode_display.short_description = 'บาร์โค้ด'

    def barcode_unit_detail(self, obj):
        if obj and obj.barcode_id:
            b = obj.barcode
            unit = b.unit_name or 'ชิ้น'
            factor = b.conversion_factor or 1
            return format_html(
                '<span style="color:#374151;">หน่วย: <b>{}</b> &nbsp;|&nbsp; {} ชิ้น/หน่วย</span>',
                unit, factor
            )
        return '-'
    barcode_unit_detail.short_description = 'ข้อมูลหน่วย'

    class Media:
        css = {'all': ('css/contract_admin.css',)}
        js = ('js/contract_barcode_autofill.js',)
    
@admin.register(StockAdjustment)
class StockAdjustmentAdmin(UnfoldModelAdmin):
    list_display = ['created_at', 'product', 'adjustment_type', 'quantity', 'adjustment_value', 'reason']
    list_filter = [
        ('adjustment_type', MultipleChoicesDropdownFilter),
        ('product', AutocompleteSelectMultipleFilter),
    ]
    list_filter_submit = True
    autocomplete_fields = ['product']
    search_fields = ['product__name', 'reason']

@admin.register(SalesReport)
class SalesReportAdmin(ColumnTotalsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    list_display = (
        'get_name_link', 'get_total_qty', 'get_total_revenue',
        'get_total_cost_buy', 'get_profit_margin', 'get_total_pending'
    )
    list_filter = (
        ('sales_items__sales_order__delivery_logs__shipped_date', RangeDateTimeFilter),
        ('category', AutocompleteSelectMultipleFilter),
        ('tags', AutocompleteSelectMultipleFilter),
        ('sales_items__sales_order__customer', AutocompleteSelectMultipleFilter), # Path: salesitem -> sales_order -> customer
    )
    list_filter_submit = True
    search_fields = ('name', 'barcodes__code', 'sales_items__sales_order__customer__company_name') # Path: customer__company_name

    # ⚠️ ตัว RangeDateTimeFilter ของ unfold ตั้งชื่อ param แบบ "<field>_from_0" (ต่อ underscore เดี่ยว
    # ไม่ใช่ "__" แบบ lookup ปกติ) ทำให้ Django เช็ค lookup_allowed() ของ field ที่ข้ามหลาย relation
    # (sales_items__sales_order__delivery_logs__shipped_date) ไม่เจอ แล้วตีเป็น DisallowedModelAdminLookup
    # (HTTP 400) ตอนกด Filter วันที่ ต้อง allow lookup นี้ตรงๆ ครับ
    def lookup_allowed(self, lookup, value, request=None):
        if lookup.startswith('sales_items__sales_order__delivery_logs__shipped_date'):
            return True
        return super().lookup_allowed(lookup, value, request)

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/so-detail/', self.admin_site.admin_view(self.so_detail_view), name='stocks_salesreport_so_detail'),
            path('export-detailed/', self.admin_site.admin_view(self.export_detailed_excel_view), name='stocks_salesreport_export_detailed'),
        ]
        return custom_urls + super().get_urls()

    @admin.display(description="สินค้า", ordering='name')
    def get_name_link(self, obj):
        # ลิงก์ไปหน้ารายละเอียด SO ของสินค้าตัวนี้ พร้อมพ่วง querystring (period/filter) ปัจจุบันไปด้วย
        # เพื่อให้หน้ารายละเอียดกรองช่วงเวลาเดียวกับหน้า list ที่กดเข้ามา
        request = getattr(self, '_list_request', None)
        url = reverse('admin:stocks_salesreport_so_detail', args=[obj.pk])
        qs = request.GET.urlencode() if request else ''
        if qs:
            url += f"?{qs}"
        return format_html('<a href="{}" style="font-weight:600;">{}</a>', url, obj.name)

    def _so_rows_for_product(self, request, product):
        """รวมยอดขายของสินค้าตัวนี้ตามช่วงเวลาที่กรอง (period) แยกเป็นแถวต่อ SO
        (จำนวน/มูลค่าก่อน-หลัง VAT) ใช้ร่วมกันทั้งหน้ารายละเอียด (so_detail_view) และ Export Excel"""
        from .models import SalesItem

        period = request.GET.get('period', '1year')
        now = timezone.now()
        date_filter = self._build_period_q('sales_order__', period, now)

        items = (
            SalesItem.objects
            .filter(product=product, quantity_shipped__gt=0)
            .filter(date_filter)
            .filter(self._list_filter_q(request, 'sales_order'))  # ตัวกรองลูกค้า/วันส่งเดียวกับหน้า list
            .select_related('sales_order', 'sales_order__customer', 'barcode_obj')
            .order_by('sales_order__order_date', 'sales_order__so_number')
        )

        rows_by_so = {}

        def so_row(so):
            return rows_by_so.setdefault(so.id, {
                'so_id': so.id,
                'so_number': so.so_number,
                'order_date': so.order_date,
                'status': so.get_status_display(),
                'customer_name': so.customer.company_name if so.customer else '-',
                'qty': Decimal('0'),
                'value_before_vat': Decimal('0'),
                'vat_percent': so.vat_percent or Decimal('0'),
                'pending': Decimal('0'),
            })

        for item in items:
            factor = (item.barcode_obj.conversion_factor if item.barcode_obj else None) or Decimal('1')
            qty = Decimal(item.quantity_shipped)
            row = so_row(item.sales_order)
            row['qty'] += qty
            row['value_before_vat'] += (item.sale_price * qty) / factor

        # หักใบลดหนี้ของสินค้านี้ในใบสั่งขายเดียวกัน (จำนวนเป็นชิ้น, มูลค่าก่อน VAT)
        cn_items = (CreditNoteItem.objects
                    .filter(sales_item__product=product, sales_item__sales_order_id__in=list(rows_by_so))
                    .select_related('sales_item__barcode_obj'))
        for ci in cn_items:
            factor = (ci.sales_item.barcode_obj.conversion_factor if ci.sales_item.barcode_obj else None) or Decimal('1')
            row = rows_by_so[ci.sales_item.sales_order_id]
            row['qty'] -= Decimal(ci.quantity) * Decimal(factor)
            row['value_before_vat'] -= ci.amount

        # ค้างส่ง (ยอด ณ ปัจจุบัน ของ SO ที่ยังเปิดอยู่ — ไม่ขึ้นกับช่วงเวลา เหมือนคอลัมน์ในหน้า list)
        # SO ที่ยังไม่ได้ส่งเลยก็แสดงเป็นแถวด้วย (จำนวน/มูลค่าที่ส่ง = 0)
        open_items = (SalesItem.objects.filter(product=product)
                      .filter(self._open_so_q(request, 'sales_order'))
                      .filter(quantity_ordered__gt=F('quantity_shipped'))
                      .select_related('sales_order', 'sales_order__customer'))
        for item in open_items:
            so_row(item.sales_order)['pending'] += Decimal(item.quantity_ordered - item.quantity_shipped)

        rows = []
        for row in sorted(rows_by_so.values(), key=lambda r: (r['order_date'], r['so_number'])):
            vat_amount = row['value_before_vat'] * (row['vat_percent'] / Decimal('100'))
            row['vat_amount'] = vat_amount
            row['value_after_vat'] = row['value_before_vat'] + vat_amount
            row['unit_price'] = (row['value_before_vat'] / row['qty']) if row['qty'] else Decimal('0')
            rows.append(row)
        return rows

    def so_detail_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบสินค้านี้")

        rows = self._so_rows_for_product(request, obj)
        totals = {
            'qty': sum((r['qty'] for r in rows), Decimal('0')),
            'value_before_vat': sum((r['value_before_vat'] for r in rows), Decimal('0')),
            'vat_amount': sum((r['vat_amount'] for r in rows), Decimal('0')),
            'value_after_vat': sum((r['value_after_vat'] for r in rows), Decimal('0')),
            'pending': sum((r['pending'] for r in rows), Decimal('0')),
        }

        back_url = reverse('admin:stocks_salesreport_changelist')
        back_qs = request.GET.urlencode()
        if back_qs:
            back_url += f"?{back_qs}"

        context = {
            **self.admin_site.each_context(request),
            'title': f"รายละเอียดยอดขายตาม SO: {obj.name}",
            'object': obj,
            'opts': self.model._meta,
            'rows': rows,
            'totals': totals,
            'back_url': back_url,
        }
        return TemplateResponse(request, 'admin/sales_report_so_detail.html', context)

    def export_detailed_excel_view(self, request):
        from django.core.exceptions import PermissionDenied
        from django.conf import settings
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied

        from django.db.models import Prefetch

        cl = self.get_changelist_instance(request)
        qs = self._totals_queryset(request, cl.get_queryset(request)).order_by('name').prefetch_related(
            Prefetch('barcodes', queryset=ProductBarcode.objects.order_by('id'))
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'SalesByProductReport'[:31]
        # 🎯 ให้แถวรายละเอียด (ต่อ SO) พับเก็บ/ยุบไว้เป็นค่าเริ่มต้น เหมือนไฟล์ตัวอย่าง — สรุปยอด
        # อยู่แถวใต้กลุ่มเสมอ (summaryBelow) กดปุ่ม +/- ทางซ้ายเพื่อกางดูรายละเอียดแต่ละ SO
        ws.sheet_properties.outlinePr.summaryBelow = True

        title_font = Font(bold=True, size=14)
        label_font = Font(bold=True)
        header_font = Font(bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='2563EB', end_color='2563EB', fill_type='solid')
        group_font = Font(bold=True)
        subtotal_font = Font(bold=True)
        subtotal_fill = PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid')

        period = request.GET.get('period', '1year')
        period_label = {'1year': 'ปีนี้', '4months': '4 เดือนล่าสุด', '1month': '1 เดือนล่าสุด'}.get(period, period)

        ws.append(['รายงานยอดขายแยกตามสินค้า (แยกตาม SO)'])
        ws['A1'].font = title_font
        ws.append(['ชื่อบริษัท', getattr(settings, 'COMPANY_NAME', '')])
        ws.append(['เลขผู้เสียภาษี :', getattr(settings, 'COMPANY_TAX_ID', '')])
        ws.append(['ช่วงเวลา :', period_label])
        for r in (2, 3, 4):
            ws.cell(row=r, column=1).font = label_font
        ws.append([])

        headers = [
            'บาร์โค้ดสินค้า', 'ชื่อสินค้า', 'เลขที่ SO', 'วันที่สั่งซื้อ', 'สถานะ SO', 'ลูกค้า',
            'จำนวน', 'หน่วย', 'ราคาต่อหน่วย', 'มูลค่าก่อน VAT', 'VAT (%)', 'มูลค่า VAT', 'ยอดรวมหลัง VAT', 'ค้างส่ง',
        ]
        header_row_idx = ws.max_row + 1
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=header_row_idx, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill

        for product in qs:
            rows = self._so_rows_for_product(request, product)
            if not rows:
                continue

            primary_barcode = next(iter(product.barcodes.all()), None)  # เรียงตาม id จาก prefetch (บาร์แรก = บาร์หลัก)
            barcode_code = primary_barcode.code if primary_barcode else ''

            # แถวหัวกลุ่ม: บาร์โค้ด + ชื่อสินค้า เท่านั้น (ไม่พับเก็บ อยู่นอกกรุ๊ป)
            group_row_idx = ws.max_row + 1
            ws.append([barcode_code, product.name])
            ws.cell(row=group_row_idx, column=1).font = group_font
            ws.cell(row=group_row_idx, column=2).font = group_font

            # แถวรายละเอียดต่อ SO: อยู่ใน outline level 1 + hidden=True เพื่อให้พับเก็บไว้เป็นค่าเริ่มต้น
            # (กดปุ่ม +/- ทางซ้ายของ Excel เพื่อกางออกดู เหมือนไฟล์ตัวอย่างที่เปรมส่งมา)
            for row in rows:
                ws.append([
                    None,
                    product.name,
                    row['so_number'],
                    row['order_date'],
                    row['status'],
                    row['customer_name'],
                    float(row['qty']),
                    product.unit,
                    float(row['unit_price']),
                    float(row['value_before_vat']),
                    float(row['vat_percent']),
                    float(row['vat_amount']),
                    float(row['value_after_vat']),
                    float(row['pending']),
                ])
                detail_row_idx = ws.max_row
                ws.cell(row=detail_row_idx, column=4).number_format = 'DD/MM/YYYY'
                ws.row_dimensions[detail_row_idx].outlineLevel = 1
                ws.row_dimensions[detail_row_idx].hidden = True

            total_pending = sum((r['pending'] for r in rows), Decimal('0'))
            total_qty = sum((r['qty'] for r in rows), Decimal('0'))
            total_before = sum((r['value_before_vat'] for r in rows), Decimal('0'))
            total_vat = sum((r['vat_amount'] for r in rows), Decimal('0'))
            total_after = sum((r['value_after_vat'] for r in rows), Decimal('0'))
            subtotal_row_idx = ws.max_row + 1
            ws.append([
                None, None, None, None, None, 'ยอดรวม',
                float(total_qty), None, None, float(total_before), None, float(total_vat), float(total_after),
                float(total_pending),
            ])
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=subtotal_row_idx, column=col_idx)
                cell.font = subtotal_font
                cell.fill = subtotal_fill

            ws.append([])

        for col in ws.columns:
            length = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(length + 2, 10), 45)

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        filename = f"F4_SalesByProduct_{timezone.now().strftime('%Y%m%d')}.xlsx"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        wb.save(response)
        return response

    # --- ให้การค้นหา ใช้ รูปแบบ และ หรือ ได้ ---
    def get_search_results(self, request, queryset, search_term):
        # ถ้าคนหาใช้เครื่องหมาย | ให้แยกคำแล้วใช้ Logic OR
        if '|' in search_term:
            import operator
            from django.db.models import Q
            from functools import reduce

            parts = [p.strip() for p in search_term.split('|') if p.strip()]
            # สร้าง Query แบบ (field1 OR field2) OR (field1 OR field2)
            q_objects = []
            for part in parts:
                q_part = Q()
                for field in self.search_fields:
                    q_part |= Q(**{f"{field}__icontains": part})
                q_objects.append(q_part)
            
            queryset = queryset.filter(reduce(operator.or_, q_objects)).distinct()
            return queryset, False
        
        # ถ้าไม่มี | ก็ให้ทำงานแบบปกติ (AND)
        return super().get_search_results(request, queryset, search_term)

    # ⚠️ ตัด 'export_to_excel' (action แบบแถวเดียวจาก ExportToExcelMixin) ออกจากเมนู Action —
    # เหลือ export ทางเดียวคือปุ่ม "📊 Export Excel (แยกตาม SO)" ด้านบนตาราง (เรียก
    # export_detailed_excel_view) กันสับสนว่าทำไม export ได้สองแบบไม่เหมือนกัน
    actions = ['calculate_selected_totals']

    @admin.action(description="📝 สรุปยอดรวมรายการที่เลือก")
    def calculate_selected_totals(self, request, queryset):
        from django.db.models import Sum

        # ดึงผลรวมจากตัวแปรที่เราคำนวณไว้ใน get_queryset (total_qty และ total_sales_val)
        # เนื่องจากเป็นค่าจากการ annotate เราสามารถใช้ Sum() ซ้ำใน aggregate ได้เลยครับ
        # รวมจากชุดสินค้าที่ไม่ซ้ำ (ค้นหาที่ join ตารางอื่นทำให้แถวซ้ำ)
        totals = self._totals_queryset(request, queryset).aggregate(
            sum_qty=Sum('total_qty'),
            sum_revenue=Sum('total_sales_val'),
            sum_pending=Sum('total_pending'),
        )

        total_qty = totals['sum_qty'] or 0
        total_revenue = totals['sum_revenue'] or 0
        total_pending = totals['sum_pending'] or 0
        count = queryset.values('pk').distinct().count()

        # แสดงผลเป็นแถบข้อความสีฟ้า (Info Message) ด้านบน
        self.message_user(
            request,
            f"📊 สรุปข้อมูลที่เลือก ({count} รายการ): "
            f"ส่งสำเร็จรวม: {total_qty:,.0f} ชิ้น | "
            f"ยอดขายรวม: ฿{total_revenue:,.2f} | "
            f"ค้างส่ง: {total_pending:,.0f} ชิ้น",
            messages.INFO
        )

    @staticmethod
    def _build_period_q(prefix, period, now):
        """สร้าง Q filter (สถานะ + ช่วงวันที่) โดยพารามิเตอร์ prefix คือ path ไปหา SalesOrder
        เช่น 'sales_order__' (เริ่มจาก SalesItem) หรือ 'sales_items__sales_order__' (เริ่มจาก Product)"""
        q = Q(**{f"{prefix}status__in": ['Confirmed', 'Shipped', 'Completed', 'ยืนยัน', 'ปิดงาน/ครบถ้วน', 'ส่งบางส่วน']})
        if period == '1year':
            q &= Q(**{f"{prefix}order_date__year": now.year})
        elif period == '4months':
            q &= Q(**{f"{prefix}order_date__gte": now - timedelta(days=120)})
        elif period == '1month':
            q &= Q(**{f"{prefix}order_date__gte": now - timedelta(days=30)})
        return q

    def get_queryset(self, request):
        # 1. ตั้งต้นที่สินค้า (Proxy Model)
        qs = super().get_queryset(request)

        # ⚠️ เก็บ request ไว้ใช้ใน get_name_link (list_display method รับแค่ obj ไม่มี request)
        # ปลอดภัยเพราะ get_queryset รันก่อน render list_display เสมอในการ request เดียวกัน
        self._list_request = request

        period = request.GET.get('period', '1year')
        now = timezone.now()

        # 2. ยอดต่อสินค้าคิดจาก subquery ของ SalesItem/CreditNoteItem (ไม่ join จากตัวสินค้า)
        #    ⚠️ เดิม Sum ผ่าน join sales_items ตรงๆ — พอค้นหา (join บาร์โค้ด) หรือกรองลูกค้า/วันส่ง (join เพิ่ม)
        #    แถวถูกคูณซ้ำ ยอดต่อสินค้าเลยเบิ้ล (เช่น บาร์โค้ด 2 ตัว x ลูกค้า 2 ราย = x4) และตัวกรองลูกค้า/วันส่ง
        #    ไม่มีผลกับยอด — ตอนนี้ใช้เงื่อนไขช่วงเวลา + ลูกค้า + วันส่งที่กรองกับรายการขายโดยตรง
        item_q = self._build_period_q('sales_order__', period, now) & self._list_filter_q(request, 'sales_order')
        items = (SalesItem.objects.filter(product=OuterRef('pk')).filter(item_q)
                 .order_by().values('product'))
        gross_qty = items.annotate(t=Sum('quantity_shipped')).values('t')[:1]
        # sale_price = ราคาต่อหน่วยบาร์โค้ด แต่ quantity_shipped สะสมเป็นชิ้นเสมอ
        # (ดู SalesDeliveryLog.save) จึงต้องหารด้วย conversion_factor ก่อนคูณราคา
        gross_val = items.annotate(t=Sum(
            F('sale_price') * F('quantity_shipped') / Coalesce(F('barcode_obj__conversion_factor'), Value(1)),
            output_field=DecimalField())).values('t')[:1]
        cn_base = (CreditNoteItem.objects
                   .filter(sales_item__product=OuterRef('pk'))
                   .filter(self._build_period_q('sales_item__sales_order__', period, now))
                   .filter(self._list_filter_q(request, 'sales_item__sales_order'))
                   .order_by().values('sales_item__product'))
        cn_qty = cn_base.annotate(t=Sum(
            F('quantity') * Coalesce(F('sales_item__barcode_obj__conversion_factor'), Value(1)),
            output_field=DecimalField())).values('t')[:1]
        cn_val = cn_base.annotate(t=Sum('amount')).values('t')[:1]
        # จำนวนค้างส่ง = สั่งแล้วยังส่งไม่ครบ ของ SO ที่ยังเปิดอยู่ (ยืนยัน/ส่งบางส่วน) ยอด ณ ปัจจุบัน
        # ไม่ขึ้นกับช่วงเวลา/วันส่งที่กรอง (ใบค้างส่งข้ามปีต้องยังเห็น) แต่ตามตัวกรองลูกค้า
        pending = (SalesItem.objects.filter(product=OuterRef('pk'))
                   .filter(self._open_so_q(request, 'sales_order'))
                   .order_by().values('product')
                   .annotate(t=Sum(Greatest(F('quantity_ordered') - F('quantity_shipped'), Value(0))))
                   .values('t')[:1])
        return qs.annotate(
            # 🎯 ยอด "ส่งสำเร็จ" (quantity_shipped) เท่านั้น
            _gross_qty=Coalesce(Subquery(gross_qty), Value(0), output_field=DecimalField()),
            _gross_val=Coalesce(Subquery(gross_val), Value(0), output_field=DecimalField()),
            _cn_qty=Coalesce(Subquery(cn_qty), Value(0), output_field=DecimalField()),
            _cn_val=Coalesce(Subquery(cn_val), Value(0), output_field=DecimalField()),
            total_pending=Coalesce(Subquery(pending), Value(0), output_field=DecimalField()),
        ).annotate(
            # ยอดสุทธิหลังหักใบลดหนี้
            total_qty=ExpressionWrapper(F('_gross_qty') - F('_cn_qty'), output_field=DecimalField()),
            total_sales_val=ExpressionWrapper(F('_gross_val') - F('_cn_val'), output_field=DecimalField()),
        ).filter(Q(_gross_qty__gt=0) | Q(total_pending__gt=0))  # 🎯 สินค้าที่ส่งสำเร็จในรอบนั้น หรือยังค้างส่งอยู่

    _SHIPPED_PARAM = 'sales_items__sales_order__delivery_logs__shipped_date'
    _CUSTOMER_PARAM = 'sales_items__sales_order__customer__id__exact'

    OPEN_SO_STATUSES = ('Confirmed', 'Shipped', 'ยืนยัน', 'ส่งบางส่วน')  # SO ที่ยังต้องส่งของต่อ (นับค้างส่ง)

    def _customer_q(self, request, so_path):
        customers = [v for raw in request.GET.getlist(self._CUSTOMER_PARAM) for v in raw.split(',') if v.strip()]
        return Q(**{f"{so_path}__customer_id__in": customers}) if customers else Q()

    def _open_so_q(self, request, so_path):
        """เงื่อนไขรายการขายที่นับเป็นค้างส่ง: SO ยังเปิดอยู่ + ลูกค้าตามตัวกรอง"""
        return Q(**{f"{so_path}__status__in": self.OPEN_SO_STATUSES}) & self._customer_q(request, so_path)

    def _list_filter_q(self, request, so_path):
        """ตัวกรองลูกค้า/วันส่งของหน้า list -> เงื่อนไขของรายการขาย (so_path = path ไปหา SalesOrder)"""
        from unfold.utils import parse_datetime_str
        q = self._customer_q(request, so_path)
        shipped = {}
        for side, lookup in (('from', 'gte'), ('to', 'lte')):
            date = request.GET.get(f"{self._SHIPPED_PARAM}_{side}_0")
            time = request.GET.get(f"{self._SHIPPED_PARAM}_{side}_1")
            if date and time:
                value = parse_datetime_str(f"{date} {time}")
                if value:
                    if timezone.is_naive(value):
                        value = timezone.make_aware(value)
                    shipped[f"shipped_date__{lookup}"] = value
        if shipped:
            # Exists แทน join delivery_logs (join จะทำให้รายการขายซ้ำตามจำนวนรอบส่ง ยอดเบิ้ล)
            q &= Exists(SalesDeliveryLog.objects.filter(sales_order=OuterRef(so_path), **shipped))
        return q

    def _totals_queryset(self, request, queryset):
        """ชุดสินค้าตามตัวกรอง (ไม่ซ้ำ) พร้อมยอดต่อสินค้า — ใช้รวมยอดทั้งหมด (แถว TOTAL / กล่องสรุปยอด)
        ตัวกรอง/ค้นหาที่ join ตารางอื่นทำให้แถวสินค้าซ้ำ จึงรวมจากชุด pk ที่ไม่ซ้ำแทน"""
        return self.get_queryset(request).filter(pk__in=queryset.values('pk'))

    def fast_column_totals(self, queryset, fields):
        request = self._list_request
        agg = self._totals_queryset(request, queryset).aggregate(
            qty=Sum('total_qty'),
            rev=Sum('total_sales_val'),
            buy=Sum(F('buy_price') * F('total_qty'), output_field=DecimalField()),
            pending=Sum('total_pending'),
        )
        qty, rev, buy = agg['qty'] or 0, agg['rev'] or 0, agg['buy'] or 0
        totals = {'get_total_qty': qty, 'get_total_revenue': rev,
                  'get_total_cost_buy': buy, 'get_profit_margin': rev - buy,
                  'get_total_pending': agg['pending'] or 0}
        return {f: v for f, v in totals.items() if f in fields}
    
    # 🎯 หัวใจหลัก: คำนวณยอดรวมของทั้งหน้า (Grand Total)
    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        
        try:
            # ดึงข้อมูลมาคำนวณ
            cl = response.context_data['cl']
            qs = self._totals_queryset(request, cl.get_queryset(request))

            aggregates = qs.aggregate(
                g_qty=Sum('total_qty'),
                g_rev=Sum('total_sales_val'),
                g_buy_cost=Sum(F('buy_price') * F('total_qty'), output_field=DecimalField()),
                g_pending=Sum('total_pending'),
            )

            g_rev = aggregates['g_rev'] or 0
            g_buy_cost = aggregates['g_buy_cost'] or 0
            g_profit = g_rev - g_buy_cost

            summary = {
                "qty": "{:,.0f}".format(aggregates['g_qty'] or 0),
                "rev": "{:,.2f}".format(g_rev),
                "buy": "{:,.2f}".format(g_buy_cost),
                "profit": "{:,.2f}".format(g_profit),
                "pending": "{:,.0f}".format(aggregates['g_pending'] or 0),
            }
            
            # ✅ ใช้ปีกกาคู่ {{ }} สำหรับส่วนที่เป็น JavaScript แท้ๆ
            # และใช้ {variable} สำหรับส่วนที่ดึงมาจาก Python
            summary_json = json.dumps(summary)
            export_url = reverse('admin:stocks_salesreport_export_detailed')
            request_qs = request.GET.urlencode()
            if request_qs:
                export_url += f"?{request_qs}"
            js_code = """
                <script>
                    document.addEventListener('DOMContentLoaded', function() {{
                        const data = {0};
                        const table = document.querySelector('#result_list');
                        if (table) {{
                            const tfoot = document.createElement('tfoot');
                            tfoot.innerHTML = `
                                <tr style="font-weight: bold; background: #f8f9fa; border-top: 2px solid #dee2e6;">
                                    <td></td>
                                    <td style="color: #333;">ยอดรวมทั้งหมด (TOTAL)</td>
                                    <td>${{data.qty}}</td>
                                    <td>${{data.rev}}</td>
                                    <td>${{data.buy}}</td>
                                    <td style="color: ${{parseFloat(data.profit.replace(/,/g, '')) >= 0 ? '#28a745' : '#dc3545'}}">
                                        ${{data.profit}}
                                    </td>
                                    <td>${{data.pending}}</td>
                                </tr>
                            `;
                            table.appendChild(tfoot);

                            const exportBtnWrap = document.createElement('div');
                            exportBtnWrap.style.margin = '0 0 14px 0';
                            exportBtnWrap.innerHTML = `<a href="{1}" style="display:inline-block;padding:8px 16px;background:#2563EB;color:#fff;border-radius:6px;text-decoration:none;font-weight:600;">📊 Export Excel (แยกตาม SO)</a>`;
                            table.parentElement.insertBefore(exportBtnWrap, table);
                        }}
                    }});
                </script>
            """.format(summary_json, export_url) # ✅ ใช้ .format แทน f-string เพื่อความชัวร์

            extra_context = extra_context or {}
            extra_context['summary_js'] = mark_safe(js_code)
            return super().changelist_view(request, extra_context)
            
        except Exception as e:
            # ถ้าเกิด Error ให้รันหน้าปกติไปก่อน ไม่ต้องค้าง
            print(f"Error in F4 Total: {e}")
            return response
        
    # --- ฟังก์ชันแสดงผลรายบรรทัด (เหมือนเดิม) --- -
    @admin.display(description="จำนวนขาย")
    def get_total_qty(self, obj): return f"{obj.total_qty or 0:,.0f} {obj.unit}"

    @admin.display(description="ยอดขายรวม")
    def get_total_revenue(self, obj): return f"{obj.total_sales_val or 0:,.2f}"

    @admin.display(description="ต้นทุนรวม (Buy)")
    def get_total_cost_buy(self, obj):
        return f"{(obj.buy_price or 0) * (obj.total_qty or 0):,.2f}"

    @admin.display(description="กำไร (vs Buy)")
    def get_profit_margin(self, obj):
        revenue = obj.total_sales_val or 0
        buy_cost = (obj.buy_price or 0) * (obj.total_qty or 0)
        profit = revenue - buy_cost
        color = "#28a745" if profit > 0 else "#dc3545"
        profit_display = "{:,.2f}".format(profit)
        return format_html('<b style="color: {};">{}</b>', color, profit_display)

    @admin.display(description="จำนวนค้างส่ง", ordering='total_pending')
    def get_total_pending(self, obj): return f"{obj.total_pending or 0:,.0f} {obj.unit}"

    class Media:
        js = ('js/admin_sum_selected.js',) # เรียกไฟล์ JS มาใช้งาน


@admin.register(PurchaseReport)
class PurchaseReportAdmin(ColumnTotalsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    """F5 รายงานยอดสั่งซื้อตามสินค้า — รูปแบบเดียวกับ F4 (ฝั่งซื้อ): 1 แถว = 1 สินค้า รวมยอดจากรายการใน PO
    จำนวน/ยอดสั่งซื้อคิดจาก "จำนวนที่สั่ง" ในใบ PO (รับของแล้วหรือยังก็นับ) — ไม่เกี่ยวกับการจ่ายเงิน
    นับเฉพาะ PO ที่ไม่ใช่ร่าง/ยกเลิก, ช่วงเวลา = วันที่สั่งซื้อของ PO (ไม่กรองวันที่ = ปีนี้)
    quantity_ordered/quantity_received เป็นชิ้น และ unit_price เป็นราคาต่อชิ้นเสมอ -> มูลค่า = จำนวนสั่ง x ราคา"""
    list_display = (
        'get_name_link', 'get_total_qty', 'get_total_purchase', 'get_stock', 'get_pending_in', 'get_last_6m'
    )
    list_filter = (
        ('purchaseitem__purchase_order__order_date', DjangoDateRangeFilter),
        ('category', AutocompleteSelectMultipleFilter),
        ('tags', AutocompleteSelectMultipleFilter),
        ('purchaseitem__purchase_order__supplier', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    search_fields = ('name', 'barcodes__code', 'purchaseitem__purchase_order__supplier__company_name')
    actions = ['calculate_selected_totals']

    EXCLUDED_STATUSES = ('Draft', 'Cancelled')
    # สต็อกค้างรับ = สั่งแล้วยังรับไม่ครบ ของ PO ที่ยังเปิดอยู่ (เหมือน "แผนรับ (PO)" ใน F1 แต่ไม่นับใบร่างที่ยังไม่ได้สั่งจริง)
    # เป็นยอด ณ ปัจจุบันเหมือนสต็อกปัจจุบัน ไม่ขึ้นกับช่วงวันที่/ผู้จำหน่ายที่กรอง
    PENDING_IN_STATUSES = ('Pending', 'Confirmed', 'Ordered', 'Paid', 'Loaded', 'Departed', 'Arrived',
                           'Received', 'Partially Received')
    _DATE_PARAM = 'purchaseitem__purchase_order__order_date'
    _SUPPLIER_PARAM = 'purchaseitem__purchase_order__supplier__id__exact'

    def lookup_allowed(self, lookup, value, request=None):
        # RangeDateFilter ตั้งชื่อ param แบบ "<field>_from" (ไม่ใช่ lookup ปกติ) — allow ตรงๆ เหมือน F4
        if lookup.startswith(self._DATE_PARAM):
            return True
        return super().lookup_allowed(lookup, value, request)

    def get_urls(self):
        custom_urls = [
            path('<int:object_id>/po-detail/', self.admin_site.admin_view(self.po_detail_view), name='stocks_purchasereport_po_detail'),
            path('export-detailed/', self.admin_site.admin_view(self.export_detailed_excel_view), name='stocks_purchasereport_export_detailed'),
        ]
        return custom_urls + super().get_urls()

    def _po_filter_q(self, request, po_path):
        """เงื่อนไขของ PO (po_path = path ไปหา PurchaseOrder): สถานะ + ช่วงวันที่สั่งซื้อ + ผู้จำหน่ายตามตัวกรองหน้า list
        ไม่กรองวันที่ = PO ปีนี้ (เหมือนค่าเริ่มต้นของ F4)"""
        q = ~Q(**{f"{po_path}__status__in": self.EXCLUDED_STATUSES})
        parsed = self._date_filter(request)
        if parsed:
            q &= Q(**{f"{po_path}__order_date__{k}": v for k, v in parsed.items()})
        else:
            q &= Q(**{f"{po_path}__order_date__year": timezone.localdate().year})
        suppliers = [v for raw in request.GET.getlist(self._SUPPLIER_PARAM) for v in raw.split(',') if v.strip()]
        if suppliers:
            q &= Q(**{f"{po_path}__supplier_id__in": suppliers})
        return q

    def _date_filter(self, request):
        """ช่วงวันที่สั่งซื้อจากตัวกรอง -> {'gte': date, 'lte': date} (เฉพาะฝั่งที่กรอก)"""
        from unfold.utils import parse_date_str  # ตัวเดียวกับที่ตัวกรองวันที่ของ unfold ใช้ อ่านรูปแบบวันที่ตรงกัน
        parsed = {}
        for key, side in (('gte', 'from'), ('lte', 'to')):
            raw = request.GET.get(f"{self._DATE_PARAM}_{side}")
            value = parse_date_str(raw) if raw else None
            if value:
                parsed[key] = value
        return parsed

    LAST_6M_DAYS = 182

    def _last_6m_q(self, po_path):
        """ซื้อ 6 เดือนล่าสุด: PO (ไม่ใช่ร่าง/ยกเลิก) วันที่สั่งซื้อย้อนหลัง 182 วันจากวันนี้ ถึงวันนี้
        ช่วงคงที่ ไม่ขึ้นกับช่วงวันที่/ผู้จำหน่ายที่กรอง (เหมือนสต็อกปัจจุบัน/สต็อกค้างรับ)"""
        today = timezone.localdate()
        return (~Q(**{f"{po_path}__status__in": self.EXCLUDED_STATUSES})
                & Q(**{f"{po_path}__order_date__gte": today - timedelta(days=self.LAST_6M_DAYS),
                       f"{po_path}__order_date__lte": today}))

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # ⚠️ เก็บ request ไว้ใช้ใน get_name_link / fast_column_totals (เหมือน F4)
        self._list_request = request

        # ยอดต่อสินค้าคิดจาก subquery ของ PurchaseItem (ไม่ join จากตัวสินค้า กันยอดเบิ้ลตอนค้นหา/กรอง)
        items = (PurchaseItem.objects.filter(product=OuterRef('pk'))
                 .filter(self._po_filter_q(request, 'purchase_order'))
                 .order_by().values('product'))
        qty = items.annotate(t=Sum('quantity_ordered')).values('t')[:1]
        # ยอดเป็นบาท = จำนวน x ราคา x เรทของใบ (ใบสกุล RMB/USD ไม่บวกปนกับบาท)
        value = items.annotate(t=Sum(F('quantity_ordered') * F('unit_price') * F('purchase_order__exchange_rate'),
                                     output_field=DecimalField())).values('t')[:1]
        last_6m = (PurchaseItem.objects.filter(product=OuterRef('pk')).filter(self._last_6m_q('purchase_order'))
                   .order_by().values('product').annotate(t=Sum('quantity_ordered')).values('t')[:1])
        pending_in = (PurchaseItem.objects
                      .filter(product=OuterRef('pk'), purchase_order__status__in=self.PENDING_IN_STATUSES)
                      .order_by().values('product')
                      .annotate(t=Sum(Greatest(F('quantity_ordered') - F('quantity_received'), Value(0))))
                      .values('t')[:1])
        return qs.annotate(
            total_qty=Coalesce(Subquery(qty), Value(0), output_field=DecimalField()),
            total_purchase_val=Coalesce(Subquery(value), Value(0), output_field=DecimalField()),
            total_pending_in=Coalesce(Subquery(pending_in), Value(0), output_field=DecimalField()),
            total_last_6m=Coalesce(Subquery(last_6m), Value(0), output_field=DecimalField()),
        ).filter(total_qty__gt=0)  # 🎯 โชว์เฉพาะสินค้าที่มียอดสั่งซื้อในช่วงนั้น

    def _totals_queryset(self, request, queryset):
        """ชุดสินค้าตามตัวกรอง (ไม่ซ้ำ) พร้อมยอดต่อสินค้า — ใช้รวมยอดทั้งหมด (แถว TOTAL / กล่องสรุปยอด)"""
        return self.get_queryset(request).filter(pk__in=queryset.values('pk'))

    def _aggregate(self, request, queryset):
        agg = self._totals_queryset(request, queryset).aggregate(
            qty=Sum('total_qty'), val=Sum('total_purchase_val'), stock=Sum('stock_quantity'),
            pending_in=Sum('total_pending_in'), last_6m=Sum('total_last_6m'))
        return {k: Decimal(v or 0) for k, v in agg.items()}

    def fast_column_totals(self, queryset, fields):
        agg = self._aggregate(self._list_request, queryset)
        totals = {'get_total_qty': agg['qty'], 'get_total_purchase': agg['val'],
                  'get_stock': agg['stock'], 'get_pending_in': agg['pending_in'],
                  'get_last_6m': agg['last_6m']}
        return {f: v for f, v in totals.items() if f in fields}

    @admin.action(description="📝 สรุปยอดรวมรายการที่เลือก")
    def calculate_selected_totals(self, request, queryset):
        agg = self._aggregate(request, queryset)
        count = queryset.values('pk').distinct().count()
        self.message_user(
            request,
            f"📊 สรุปข้อมูลที่เลือก ({count} รายการ): "
            f"สั่งซื้อรวม: {agg['qty']:,.0f} ชิ้น | "
            f"ยอดสั่งซื้อรวม: ฿{agg['val']:,.2f} | "
            f"สต็อกปัจจุบัน: {agg['stock']:,.0f} ชิ้น | "
            f"สต็อกค้างรับ: {agg['pending_in']:,.0f} ชิ้น | "
            f"ซื้อ 6 เดือนล่าสุด: {agg['last_6m']:,.0f} ชิ้น",
            messages.INFO
        )

    @admin.display(description="สินค้า", ordering='name')
    def get_name_link(self, obj):
        # ลิงก์ไปหน้ารายละเอียด PO ของสินค้าตัวนี้ พร้อมพ่วงตัวกรองปัจจุบันไปด้วย
        request = getattr(self, '_list_request', None)
        url = reverse('admin:stocks_purchasereport_po_detail', args=[obj.pk])
        qs = request.GET.urlencode() if request else ''
        if qs:
            url += f"?{qs}"
        return format_html('<a href="{}" style="font-weight:600;">{}</a>', url, obj.name)

    @admin.display(description="จำนวนสั่งซื้อ", ordering='total_qty')
    def get_total_qty(self, obj): return f"{obj.total_qty or 0:,.0f} {obj.unit}"

    @admin.display(description="ยอดสั่งซื้อรวม", ordering='total_purchase_val')
    def get_total_purchase(self, obj): return f"{obj.total_purchase_val or 0:,.2f}"

    @admin.display(description="สต็อกปัจจุบัน", ordering='stock_quantity')
    def get_stock(self, obj): return f"{obj.stock_quantity or 0:,.0f} {obj.unit}"

    @admin.display(description="สต็อกค้างรับ", ordering='total_pending_in')
    def get_pending_in(self, obj): return f"{obj.total_pending_in or 0:,.0f} {obj.unit}"

    @admin.display(description="ซื้อ 6 เดือนล่าสุด", ordering='total_last_6m')
    def get_last_6m(self, obj): return f"{obj.total_last_6m or 0:,.0f} {obj.unit}"

    def _po_rows_for_product(self, request, product):
        """ยอดสั่งซื้อของสินค้าตัวนี้ตามตัวกรอง แยกเป็นแถวต่อ PO (ใช้ทั้งหน้ารายละเอียดและ Export Excel)
        + PO ที่ยังเปิดอยู่และค้างรับแม้อยู่นอกช่วงที่กรอง (ค้างรับเป็นยอด ณ ปัจจุบัน เหมือนคอลัมน์ในหน้า list
        — ใบนอกช่วง: แสดงเฉพาะค้างรับ ไม่นับจำนวน/ยอดสั่งซื้อ เพื่อให้ยอดรวมตรงกับหน้า list)"""
        rows_by_po = {}

        def po_row(po):
            return rows_by_po.setdefault(po.id, {
                'po_id': po.id,
                'po_number': po.po_number,
                'order_date': po.order_date,
                'status': po.get_status_display(),
                'supplier_name': po.supplier.company_name if po.supplier_id else '-',
                'ordered': Decimal('0'),
                'received': Decimal('0'),
                'value_before_vat': Decimal('0'),
                'vat_percent': po.vat_percent or Decimal('0'),
                'pending': Decimal('0'),
            })

        items = (PurchaseItem.objects
                 .filter(product=product, quantity_ordered__gt=0)
                 .filter(self._po_filter_q(request, 'purchase_order'))
                 .select_related('purchase_order', 'purchase_order__supplier'))
        for item in items:
            row = po_row(item.purchase_order)
            row['ordered'] += Decimal(item.quantity_ordered)
            row['received'] += Decimal(item.quantity_received or 0)
            # มูลค่าเป็นบาท (ราคาในใบ x เรทของใบ) ให้ตรงกับหน้า list
            row['value_before_vat'] += (Decimal(item.quantity_ordered) * (item.unit_price or Decimal('0'))
                                        * (item.purchase_order.exchange_rate or Decimal('1')))

        open_items = (PurchaseItem.objects
                      .filter(product=product, purchase_order__status__in=self.PENDING_IN_STATUSES,
                              quantity_ordered__gt=F('quantity_received'))
                      .select_related('purchase_order', 'purchase_order__supplier'))
        for item in open_items:
            po_row(item.purchase_order)['pending'] += Decimal(item.quantity_ordered - (item.quantity_received or 0))

        rows = []
        for row in sorted(rows_by_po.values(), key=lambda r: (r['order_date'], r['po_number'])):
            vat_amount = row['value_before_vat'] * (Decimal(row['vat_percent']) / Decimal('100'))
            row['vat_amount'] = vat_amount
            row['value_after_vat'] = row['value_before_vat'] + vat_amount
            row['unit_price'] = (row['value_before_vat'] / row['ordered']) if row['ordered'] else Decimal('0')
            rows.append(row)
        return rows

    def po_detail_view(self, request, object_id):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404("ไม่พบสินค้านี้")

        rows = self._po_rows_for_product(request, obj)
        totals = {k: sum((r[k] for r in rows), Decimal('0'))
                  for k in ('ordered', 'received', 'value_before_vat', 'vat_amount', 'value_after_vat', 'pending')}

        back_url = reverse('admin:stocks_purchasereport_changelist')
        back_qs = request.GET.urlencode()
        if back_qs:
            back_url += f"?{back_qs}"

        context = {
            **self.admin_site.each_context(request),
            'title': f"รายละเอียดยอดสั่งซื้อตาม PO: {obj.name}",
            'object': obj,
            'opts': self.model._meta,
            'rows': rows,
            'totals': totals,
            'back_url': back_url,
        }
        return TemplateResponse(request, 'admin/purchase_report_po_detail.html', context)

    def _period_label(self, request):
        date_from = request.GET.get(f"{self._DATE_PARAM}_from")
        date_to = request.GET.get(f"{self._DATE_PARAM}_to")
        if date_from or date_to:
            return f"{date_from or '...'} - {date_to or '...'}"
        return f"ปีนี้ ({timezone.localdate().year})"

    def export_detailed_excel_view(self, request):
        from django.core.exceptions import PermissionDenied
        from django.conf import settings
        from django.db.models import Prefetch
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied

        cl = self.get_changelist_instance(request)
        qs = self._totals_queryset(request, cl.get_queryset(request)).order_by('name').prefetch_related(
            Prefetch('barcodes', queryset=ProductBarcode.objects.order_by('id'))
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'PurchaseByProductReport'[:31]
        # แถวรายละเอียด (ต่อ PO) พับเก็บไว้เป็นค่าเริ่มต้น สรุปยอดอยู่ใต้กลุ่ม — เหมือน Export ของ F4
        ws.sheet_properties.outlinePr.summaryBelow = True

        title_font = Font(bold=True, size=14)
        label_font = Font(bold=True)
        header_font = Font(bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='2563EB', end_color='2563EB', fill_type='solid')
        group_font = Font(bold=True)
        subtotal_font = Font(bold=True)
        subtotal_fill = PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid')

        ws.append(['รายงานยอดสั่งซื้อแยกตามสินค้า (แยกตาม PO)'])
        ws['A1'].font = title_font
        ws.append(['ชื่อบริษัท', getattr(settings, 'COMPANY_NAME', '')])
        ws.append(['เลขผู้เสียภาษี :', getattr(settings, 'COMPANY_TAX_ID', '')])
        ws.append(['ช่วงเวลา :', self._period_label(request)])
        for r in (2, 3, 4):
            ws.cell(row=r, column=1).font = label_font
        ws.append([])

        headers = [
            'บาร์โค้ดสินค้า', 'ชื่อสินค้า', 'เลขที่ PO', 'วันที่สั่งซื้อ', 'สถานะ PO', 'ผู้จำหน่าย',
            'จำนวนสั่ง', 'รับแล้ว', 'หน่วย', 'ราคาต่อหน่วย (บาท)', 'มูลค่าก่อน VAT (บาท)', 'VAT (%)', 'มูลค่า VAT (บาท)',
            'ยอดรวมหลัง VAT (บาท)',
            'ค้างรับ',
        ]
        header_row_idx = ws.max_row + 1
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=header_row_idx, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill

        for product in qs:
            rows = self._po_rows_for_product(request, product)
            if not rows:
                continue

            primary_barcode = next(iter(product.barcodes.all()), None)
            barcode_code = primary_barcode.code if primary_barcode else ''

            group_row_idx = ws.max_row + 1
            ws.append([barcode_code, product.name])
            ws.cell(row=group_row_idx, column=1).font = group_font
            ws.cell(row=group_row_idx, column=2).font = group_font

            for row in rows:
                ws.append([
                    None,
                    product.name,
                    row['po_number'],
                    row['order_date'],
                    row['status'],
                    row['supplier_name'],
                    float(row['ordered']),
                    float(row['received']),
                    product.unit,
                    float(row['unit_price']),
                    float(row['value_before_vat']),
                    float(row['vat_percent']),
                    float(row['vat_amount']),
                    float(row['value_after_vat']),
                    float(row['pending']),
                ])
                detail_row_idx = ws.max_row
                ws.cell(row=detail_row_idx, column=4).number_format = 'DD/MM/YYYY'
                ws.row_dimensions[detail_row_idx].outlineLevel = 1
                ws.row_dimensions[detail_row_idx].hidden = True

            subtotal_row_idx = ws.max_row + 1
            ws.append([
                None, None, None, None, None, 'ยอดรวม',
                float(sum((r['ordered'] for r in rows), Decimal('0'))),
                float(sum((r['received'] for r in rows), Decimal('0'))),
                None, None,
                float(sum((r['value_before_vat'] for r in rows), Decimal('0'))),
                None,
                float(sum((r['vat_amount'] for r in rows), Decimal('0'))),
                float(sum((r['value_after_vat'] for r in rows), Decimal('0'))),
                float(sum((r['pending'] for r in rows), Decimal('0'))),
            ])
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=subtotal_row_idx, column=col_idx)
                cell.font = subtotal_font
                cell.fill = subtotal_fill

            ws.append([])

        for col in ws.columns:
            length = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(length + 2, 10), 45)

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        filename = f"F5_PurchaseByProduct_{timezone.now().strftime('%Y%m%d')}.xlsx"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        wb.save(response)
        return response

    # --- ค้นหาแบบ "หรือ" ด้วยเครื่องหมาย | เหมือน F4 ---
    def get_search_results(self, request, queryset, search_term):
        if '|' in search_term:
            import operator
            from functools import reduce
            parts = [p.strip() for p in search_term.split('|') if p.strip()]
            q_objects = []
            for part in parts:
                q_part = Q()
                for field in self.search_fields:
                    q_part |= Q(**{f"{field}__icontains": part})
                q_objects.append(q_part)
            return queryset.filter(reduce(operator.or_, q_objects)).distinct(), False
        return super().get_search_results(request, queryset, search_term)

    # 🎯 แถวยอดรวมทั้งหมด (TOTAL) ท้ายตาราง + ปุ่ม Export Excel (แยกตาม PO) เหนือตาราง — เหมือน F4
    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        try:
            cl = response.context_data['cl']
            agg = self._aggregate(request, cl.get_queryset(request))
            summary = {
                "qty": "{:,.0f}".format(agg['qty']),
                "val": "{:,.2f}".format(agg['val']),
                "stock": "{:,.0f}".format(agg['stock']),
                "pending_in": "{:,.0f}".format(agg['pending_in']),
                "last_6m": "{:,.0f}".format(agg['last_6m']),
            }
            export_url = reverse('admin:stocks_purchasereport_export_detailed')
            request_qs = request.GET.urlencode()
            if request_qs:
                export_url += f"?{request_qs}"
            js_code = """
                <script>
                    document.addEventListener('DOMContentLoaded', function() {{
                        const data = {0};
                        const table = document.querySelector('#result_list');
                        if (table) {{
                            const tfoot = document.createElement('tfoot');
                            tfoot.innerHTML = `
                                <tr style="font-weight: bold; background: #f8f9fa; border-top: 2px solid #dee2e6;">
                                    <td></td>
                                    <td style="color: #333;">ยอดรวมทั้งหมด (TOTAL)</td>
                                    <td>${{data.qty}}</td>
                                    <td>${{data.val}}</td>
                                    <td>${{data.stock}}</td>
                                    <td>${{data.pending_in}}</td>
                                    <td>${{data.last_6m}}</td>
                                </tr>
                            `;
                            table.appendChild(tfoot);

                            const exportBtnWrap = document.createElement('div');
                            exportBtnWrap.style.margin = '0 0 14px 0';
                            exportBtnWrap.innerHTML = `<a href="{1}" style="display:inline-block;padding:8px 16px;background:#2563EB;color:#fff;border-radius:6px;text-decoration:none;font-weight:600;">📊 Export Excel (แยกตาม PO)</a>`;
                            table.parentElement.insertBefore(exportBtnWrap, table);
                        }}
                    }});
                </script>
            """.format(json.dumps(summary), export_url)
            extra_context = extra_context or {}
            extra_context['summary_js'] = mark_safe(js_code)
            return super().changelist_view(request, extra_context)
        except Exception as e:
            print(f"Error in F5 Total: {e}")
            return response

    class Media:
        js = ('js/admin_sum_selected.js',)

# 2. ตั้งค่า Admin ตัวเดียวจบ
# A5: SO มีรับเงินจริงแล้ว (ยอดบวก ไม่นับรายการหัก DC/Rebate)
SO_HAS_RECEIVED = Exists(SalesPayment.objects.filter(order=OuterRef('sales_order'), amount__gt=0, deduction_kind=''))


class PaidRadioFilter(UnfoldRadioFilter):
    title = "Paid"
    parameter_name = 'paid'

    def lookups(self, request, model_admin):
        return (('1', 'รับเงินแล้ว (บางส่วน/ทั้งหมด)'), ('0', 'ยังไม่รับ'))

    def queryset(self, request, queryset):
        paid = Q(is_revenue_confirmed=True) | Q(has_received=True)
        if self.value() == '1':
            return queryset.filter(paid)
        if self.value() == '0':
            return queryset.exclude(paid)
        return queryset


@admin.register(ShipmentAccounting)
class ShipmentAccountingAdmin(ColumnTotalsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    # ✅ เพิ่ม Action ที่ต้องการให้โชว์แยกกันใน List นี้ครับ
    # ยืนยัน DC / Rebate แยกเมนูกัน (ปกติไม่ได้ยืนยันพร้อมกัน) — ทั้งสองเมนูลงรายการหักในเดือนที่เลือกด้วย
    # ไม่มีเมนูสรุปยอด: กล่องสรุปด้านบน (admin_sum_selected.js) อัปเดตตามการติ๊กอยู่แล้ว
    actions = [
        'confirm_dc_only',
        'confirm_rebate_only',
        'receive_payment',
        'export_to_excel',
    ]

    list_display = (
        'short_shipped_date', 'get_iv_number', 'product', 'quantity_shipped',
        'get_revenue_no_vat', 'get_revenue_inc_vat',
        'get_dc_value', 'get_rebate_value',
        'get_paid', 'is_dc_confirmed', 'is_rebate_confirmed'
    )

    list_filter = (
        ('shipped_date', RangeDateTimeFilter),
        PaidRadioFilter,
        ('is_dc_confirmed', BooleanRadioFilter),
        ('is_rebate_confirmed', BooleanRadioFilter),
        ('sales_order__customer', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    
    search_fields = ('sales_order__receipts__receipt_number', 'sales_order__so_number', 'product__name',
                     'product__barcodes__code')
    search_help_text = "ค้นหลายคำใช้ | ยกเว้นใส่ - หน้าคำ เช่น -IV-202610-0076"
    ordering = ('-shipped_date', 'sales_order__so_number')

    def get_queryset(self, request):
        # แถวรับคืนจากใบลดหนี้ไม่เข้าหน้านี้ — ยอดลดหนี้หักจากยอดค้างรับของใบสั่งขายโดยตรงแล้ว
        # เลข IV = ใบกำกับของ SO + วันที่ส่ง (1 วันส่งของ = 1 ใบ, ดู sync_receipts_for_sales_order)
        iv = (SalesReceipt.objects.filter(sales_order=OuterRef('sales_order'), is_cancelled=False,
                                          shipped_date=OuterRef('ship_day'))
              .values('receipt_number')[:1])

        def month_of(kind):
            return Subquery(SalesPayment.objects.filter(deduction_log=OuterRef('pk'), deduction_kind=kind)
                            .values('deduct_month')[:1])
        return super().get_queryset(request).filter(credit_note_item__isnull=True).select_related(
            'sales_order', 'sales_order__customer', 'product'
        ).annotate(ship_day=TruncDate('shipped_date')).annotate(
            iv_number=Subquery(iv), dc_month=month_of('DC'), rebate_month=month_of('REBATE'),
            has_received=SO_HAS_RECEIVED)

    @admin.display(description="Paid", boolean=True, ordering='is_revenue_confirmed')
    def get_paid(self, obj):
        # ✓ เมื่อยืนยันรับเงินแล้ว หรือ SO มีรับเงินแล้ว (บางส่วน/ทั้งหมด) — แสดงผลอย่างเดียว ไม่ติ๊ก flag จริง
        # (flag ล็อคการแก้ SO / รายการรับเงินใน A4 ถ้าติ๊กเองตอนรับบางส่วน จะแก้รายการรับเงินต่อไม่ได้)
        return bool(obj.is_revenue_confirmed or getattr(obj, 'has_received', False))

    # --- ให้การค้นหา ใช้ รูปแบบ และ หรือ ได้ + คำขึ้นต้นด้วย - = ยกเว้น ---
    # ยกเว้นผ่านช่องค้นหา (เช่น -IV-202610-0076) แล้ว "Select all" ได้ทุกหน้า — เอาติ๊กออกทีละแถวจะยกเลิกการเลือกทุกหน้า
    # ยกเว้นตามเลข IV ของแถวเอง (iv_number) ไม่ใช่ทุก IV ของ SO — วันส่งอื่นของ SO เดียวกันไม่หลุดไปด้วย
    def get_search_results(self, request, queryset, search_term):
        terms = search_term.split()
        excludes = [t[1:] for t in terms if t.startswith('-') and len(t) > 1]
        if excludes:
            rest = ' '.join(t for t in terms if not (t.startswith('-') and len(t) > 1))
            queryset, may_dup = self.get_search_results(request, queryset, rest) if rest else (queryset, False)
            for ex in excludes:
                queryset = queryset.exclude(Q(iv_number__icontains=ex) | Q(sales_order__so_number__icontains=ex)
                                            | Q(product__name__icontains=ex))
            return queryset, may_dup
        # ถ้าคนหาใช้เครื่องหมาย | ให้แยกคำแล้วใช้ Logic OR
        if '|' in search_term:
            import operator
            from functools import reduce

            parts = [p.strip() for p in search_term.split('|') if p.strip()]
            # สร้าง Query แบบ (field1 OR field2) OR (field1 OR field2)
            q_objects = []
            for part in parts:
                q_part = Q()
                for field in self.search_fields:
                    q_part |= Q(**{f"{field}__icontains": part})
                q_objects.append(q_part)

            queryset = queryset.filter(reduce(operator.or_, q_objects)).distinct()
            return queryset, False

        # ถ้าไม่มี | ก็ให้ทำงานแบบปกติ (AND)
        return super().get_search_results(request, queryset, search_term)

    # --- 📅 จัดการวันที่ ---
    def short_shipped_date(self, obj):
        if obj.shipped_date:
            # เก็บเป็น UTC — แปลงเป็นเวลาไทยก่อนแสดง (เดิมโชว์ 03:00 แทน 10:00)
            return timezone.localtime(obj.shipped_date).strftime('%d/%m/%y %H:%M')
        return "-"
    short_shipped_date.short_description = "วันที่ส่ง"
    short_shipped_date.admin_order_field = 'shipped_date'

    # --- 📊 สรุปยอด: กล่องสรุป (admin_sum_selected.js) แทนแบนเนอร์เดิมที่ไม่เปลี่ยนตามการติ๊ก ---
    # แถวเยอะ (หลายพันรายการ) -> รวมด้วย DB ทีเดียว แทนการไล่คำนวณทีละแถว
    def fast_column_totals(self, queryset, fields):
        exprs = {
            'quantity_shipped': Sum('quantity_shipped'),
            'get_revenue_no_vat': Sum('shipment_value'),
            'get_dc_value': Sum('dc_amount'),
            'get_rebate_value': Sum('rebate_amount'),
        }
        wanted = {f: exprs[f] for f in fields if f in exprs}
        totals = {}
        # ค้นหาที่ join ตารางอื่น (เช่น บาร์โค้ดของสินค้า) ทำให้แถวซ้ำ -> รวมจากชุด pk ที่ไม่ซ้ำ
        queryset = self.model.objects.filter(pk__in=queryset.values('pk'))
        if wanted:
            result = queryset.order_by().aggregate(**wanted)
            totals = {f: (v or Decimal(0)) for f, v in result.items()}
        if 'get_revenue_inc_vat' in fields:
            # รวม VAT แบบเดียวกับ calculate_revenue_total (VAT ของ SO -> ของลูกค้า) — รวมยอดแยกตามอัตราแล้วคูณใน Python
            total = Decimal(0)
            for row in (queryset.order_by().values('sales_order__vat_percent', 'sales_order__customer__vat')
                        .annotate(s=Sum('shipment_value'))):
                vat = row['sales_order__vat_percent']
                if vat is None:
                    vat = row['sales_order__customer__vat'] or 0
                total += (row['s'] or 0) * (1 + Decimal(str(vat)) / 100)
            totals['get_revenue_inc_vat'] = total
        return totals

    # --- 💰 ฟังก์ชันคำนวณเงินต่างๆ ---
    def get_revenue_inc_vat(self, obj):
        return f"{obj.calculate_revenue_total():,.2f}" # ✅ เรียกจาก Model สั้นๆ
    get_revenue_inc_vat.short_description = "incl.VAT"

    def get_revenue_no_vat(self, obj):
        return f"{obj.shipment_value:,.2f}"
    get_revenue_no_vat.short_description = "excl.VAT"

    @staticmethod
    def _amount_with_month(amount, month):
        if not amount:
            return "-"
        if month:
            return format_html('<b>฿{}</b><br><small style="color:#2563eb">หัก {}</small>',
                               f"{amount:,.2f}", thai_month_label(month))
        return format_html('<b>฿{}</b>', f"{amount:,.2f}")

    def get_dc_value(self, obj):
        return self._amount_with_month(obj.dc_amount or Decimal('0'), getattr(obj, 'dc_month', None))
    get_dc_value.short_description = "ยอดDC"

    def get_rebate_value(self, obj):
        return self._amount_with_month(obj.rebate_amount or Decimal('0'), getattr(obj, 'rebate_month', None))
    get_rebate_value.short_description = "ยอดRebate"

    # 🎯 5. ยอด ที่ยืนยันทั้งหมด จะถูกบันทึกย้อนไปใน salesorder และ incomereport
    def _confirm_revenue(self, obj):
        # SO ที่ขายแฟคตอริ่งแล้ว มีแถวรับเงิน (เบิกล่วงหน้า + ส่วนที่เหลือ) ครบยอดอยู่แล้ว — ไม่สร้างยอดรับซ้ำ
        receipt = obj.sales_order.receipts.filter(
            is_cancelled=False, shipped_date=_delivery_local_date(obj.shipped_date)).first()
        is_factored = factoring_blocker(obj.sales_order, receipt) is not None
        if obj.is_revenue_confirmed and not is_factored:
            SalesPayment.objects.update_or_create(
                order=obj.sales_order,
                remark__icontains=f"ยอดส่งของ {obj.shipping_no}",
                defaults={
                    'amount': obj.calculate_revenue_total(), # ✅ ใช้ตัวเลขดิบๆ ไปบันทึก
                    'payment_date': obj.confirmed_date or obj.shipped_date,
                    'remark': f"✔ ยอดส่งของเลขที่ {obj.shipping_no}"
                }
            )

    # 🎯 5. ยอดที่ยืนยันจะถูกบันทึกย้อนไปใน salesorder และ incomereport
    # รายการหัก DC/Rebate: 1 แถวต่อรายการส่งของ + ประเภท (เดิมเช็คซ้ำด้วย remark ที่ไม่ตรงกัน -> บันทึกซ้ำแล้วหักซ้ำ)
    # ในหน้าแก้ไข สร้าง/ลบเฉพาะตอนติ๊กเปลี่ยนจริง — รายการเก่าที่ติ๊กไว้โดยไม่มีรายการหัก (ล้างข้อมูลก่อน 26/7/69) ไม่ถูกสร้างย้อนหลัง
    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        changed = form.changed_data if form is not None else []
        # ยอดรับเงินสร้างเฉพาะตอนติ๊ก Paid จริง — แถวที่ติ๊กไว้โดยไม่มีรายการรับเงิน (เช่น Big C ก่อน ต.ค. 69
        # ขายแฟคตอริ่งแล้ว, รายการเก่าก่อน 26/7/69) แก้ DC/Rebate ในหน้าแก้ไขแล้วไม่สร้างยอดรับเต็มจำนวนขึ้นมาเอง
        if form is None or 'is_revenue_confirmed' in changed:
            self._confirm_revenue(obj)
        for kind, flag in (('DC', 'is_dc_confirmed'), ('REBATE', 'is_rebate_confirmed')):
            if flag not in changed:
                continue
            existing = obj.deductions.filter(deduction_kind=kind).first()
            if getattr(obj, flag):
                month = existing.deduct_month if existing else datetime.date.today().replace(day=1)
                apply_dc_rebate_deduction(obj, kind, month)
            elif existing:
                existing.delete()

    def _confirm_with_month(self, request, queryset, kinds, revenue, action_name, title):
        """ขั้นที่ 2 ของ action ยืนยัน DC/Rebate: เลือกรอบเดือนที่จะหัก (หักจากเงินเข้าของลูกค้าในเดือนนั้น)"""
        if 'apply' in request.POST:
            form = DeductMonthForm(request.POST)
            logs = list(queryset.select_related('sales_order__customer', 'product'))
            adjustment = form.cleaned_data.get('adjustment') if form.is_valid() else None
            customers = {log.sales_order.customer_id for log in logs}
            if adjustment is not None and (len(kinds) != 1 or len(customers) != 1 or None in customers):
                form.add_error('adjustment', "ปรับยอดได้เมื่อรายการที่เลือกเป็นลูกค้าเดียวกันทั้งหมด")
            if form.is_valid():
                month = form.cleaned_data['month']
                if adjustment is not None:
                    set_deduction_adjustment(customers.pop(), month, kinds[0], adjustment)
                for log in logs:
                    if revenue and not log.is_revenue_confirmed:
                        log.is_revenue_confirmed = True
                        self.save_model(request, log, None, True)
                # คำนวณแฟคตอริ่งครั้งเดียวตอนจบ (ทีละแถว = หลายร้อยแถวช้าจน timeout)
                count = apply_dc_rebate_deductions_bulk(logs, kinds, month)
                names = ' + '.join('DC' if k == 'DC' else 'Rebate' for k in kinds)
                note = ''
                if adjustment:
                    note = f" (ปรับยอด {names} {adjustment:+,.2f})"
                elif adjustment is not None:
                    note = " (ลบยอดปรับแล้ว)"
                self.message_user(request, f"ยืนยัน {names} {count} รายการ หักรอบ {thai_month_label(month)} แล้ว{note}",
                                  messages.SUCCESS)
                return None
        else:
            form = DeductMonthForm()
        rows = list(queryset.select_related('sales_order__customer', 'product').order_by('shipped_date'))
        return TemplateResponse(request, 'admin/stocks/shipmentaccounting/deduct_month.html', {
            **self.admin_site.each_context(request),
            'title': title, 'opts': self.model._meta, 'rows': rows, 'form': form,
            'show_dc': 'DC' in kinds, 'show_rebate': 'REBATE' in kinds,
            'total_dc': sum((r.dc_amount or 0 for r in rows), Decimal(0)),
            'total_rebate': sum((r.rebate_amount or 0 for r in rows), Decimal(0)),
            'action_name': action_name, 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })

    # --- ✅ Actions ---
    @admin.action(description="💰 รับเงินตามยอดค้าง (เลือกบัญชีที่รับ)")
    def receive_payment(self, request, queryset):
        """เหมือน A1/A2: รับเงินของใบ IV ที่รายการส่งของที่ติ๊กอยู่ (1 วันส่งของของ SO = 1 ใบ, หลายสินค้าใบเดียวกันรับครั้งเดียว)
        ไม่ติ๊ก is_revenue_confirmed — flag นั้นล็อคตารางรับเงินใน S2 และ save_model จะสร้างยอดรับเต็มจำนวนซ้ำ
        (ช่อง Paid โชว์ ✓ จากรับเงินของ SO อยู่แล้ว)"""
        logs = list(queryset.select_related('sales_order__customer'))
        keys = {(log.sales_order_id, _delivery_local_date(log.shipped_date)) for log in logs}
        cond = Q(pk__in=[])
        for so_id, day in keys:
            cond |= Q(sales_order_id=so_id, shipped_date=day)
        receipts = SalesReceipt.objects.filter(cond, is_cancelled=False)
        found = set(receipts.values_list('sales_order_id', 'shipped_date'))
        no_iv, seen = [], set()
        for log in logs:
            key = (log.sales_order_id, _delivery_local_date(log.shipped_date))
            if key in found or key in seen:
                continue
            seen.add(key)
            no_iv.append((SimpleNamespace(
                receipt_number=f"{log.sales_order.so_number} ส่ง {key[1]:%d/%m/%Y}", sales_order=log.sales_order),
                "ยังไม่มีใบกำกับ (IV) ของวันส่งนี้"))
        return receive_payment_flow(self, request, receipts, list(queryset.values_list('pk', flat=True)),
                                    'receive_payment', extra_skipped=no_iv)

    @admin.action(description="🚚 ยืนยัน DC และลงบัญชีในเดือนที่เลือก")
    def confirm_dc_only(self, request, queryset):
        return self._confirm_with_month(request, queryset, ['DC'], False, 'confirm_dc_only', "ยืนยันค่า DC")

    @admin.action(description="🎁 ยืนยัน Rebate และลงบัญชีในเดือนที่เลือก")
    def confirm_rebate_only(self, request, queryset):
        return self._confirm_with_month(request, queryset, ['REBATE'], False, 'confirm_rebate_only',
                                        "ยืนยันยอด Rebate")

    @admin.display(description="เลขที่ IV", ordering='iv_number')
    def get_iv_number(self, obj):
        return getattr(obj, 'iv_number', None) or obj.sales_order.so_number

    class Media:
        js = ('js/admin_sum_selected.js',) # เรียกไฟล์ JS มาใช้งาน

@admin.register(InternationalPurchaseTracking)
class InternationalPurchaseTrackingAdmin(ExportToExcelMixin, UnfoldModelAdmin):
    # ✅ ย่อหน้า (Indent) ต้องตรงกันแบบนี้ครับ สีแดงถึงจะหาย
    actions = ['export_to_excel']
    list_display = ('po_number', 'supplier', 'status', 'payment_status', 'display_tracking_table')
    list_filter = (
        ('status', MultipleChoicesDropdownFilter),
        ('supplier', AutocompleteSelectMultipleFilter),
        ('order_date', DjangoDateRangeFilter),
    )
    list_filter_submit = True
    
    # ⚠️ สำคัญมาก: ใน models.py ของเปรม Supplier ใช้ชื่อฟิลด์ 'company_name' ไม่ใช่ 'name'
    search_fields = ('po_number', 'supplier__company_name') 
    # สถานะการเงินคำนวณจากรายการจ่ายเงิน (A3) เท่านั้น — เลือกเองไม่ได้
    readonly_fields = ('payment_status',)

    def get_queryset(self, request):
        # ให้โชว์เฉพาะ Supplier ที่เป็น 'International' เท่านั้น
        # Timeline Paid / Full Paid: วันที่จ่ายครั้งแรก / ครั้งล่าสุด จากรายการจ่ายเงิน (A3)
        logs = PurchasePaymentLog.objects.filter(purchase_order=OuterRef('pk')).order_by()
        return super().get_queryset(request).filter(supplier__type='International').annotate(
            _first_paid=Subquery(logs.order_by('payment_date', 'id').values('payment_date')[:1]),
            _last_paid=Subquery(logs.order_by('-payment_date', '-id').values('payment_date')[:1]),
        )
    
    def display_tracking_table(self, obj):
        from django.utils.safestring import mark_safe
        
        # 🎯 เตรียมข้อมูล Milestone (ชื่อ, วันที่)
        # Paid = จ่ายครั้งแรก (มัดจำ), Full Paid = จ่ายครบ — ตามสถานะการเงิน/รายการจ่ายเงินใน P2/A3
        # ใบเก่าที่ยังไม่มีรายการจ่ายเงิน ใช้ "วันที่จ่ายเงิน" ที่กรอกไว้แทน
        first_paid = getattr(obj, '_first_paid', None)
        last_paid = getattr(obj, '_last_paid', None)
        paid = first_paid or (obj.paid_date if obj.payment_status in ('Partial', 'Paid', 'SETTLED') else None)
        full_paid = (last_paid or obj.paid_date) if obj.payment_status in ('Paid', 'SETTLED') else None
        milestones = [
            ('Ordered', obj.order_date),
            ('Paid', paid),
            ('Full Paid', full_paid),
            ('Loaded', obj.loaded_date),
            ('Departed', obj.departed_date),
            ('Arrived', obj.arrived_date),
            ('Received', obj.received_date),
        ]
        
        # ส่วนแสดงผล Related PO (ถ้ามี)
        rel_po_html = ""
        if obj.related_po:
            rel_po_html = f"<div style='margin-bottom:5px; color:#666;'>🔗 เชื่อมโยงกับ: <b>{obj.related_po.po_number}</b></div>"
        
        headers = "".join([f"<th style='border:1px solid #ddd; padding:4px; background:#f8f9fa; font-size:10px;'>{m[0]}</th>" for m in milestones])
        
        cells = ""
        for name, date in milestones:
            # 🛡️ ป้องกันกรณีข้อมูลไม่ใช่ Date object (เช่น เป็น String หรือ None)
            if date and hasattr(date, 'strftime'):
                date_str = date.strftime('%d/%m/%y')
            else:
                date_str = "-"
            
            # เช็กสถานะปัจจุบันเพื่อเน้นสี (สถานะ Paid + จ่ายครบแล้ว -> เน้นช่อง Full Paid)
            current = obj.status
            if current == 'Paid' and full_paid:
                current = 'Full Paid'
            is_active = (current == name)
            color = "#28a745" if is_active else "#666"
            weight = "bold" if is_active else "normal"
            bg = "#e8f5e9" if is_active else "transparent"
            
            cells += f"<td style='border:1px solid #ddd; padding:4px; color:{color}; font-weight:{weight}; background:{bg};'>{date_str}</td>"

        return mark_safe(
            f"{rel_po_html}"
            f"<table style='width:100%; text-align:center; border-collapse:collapse; font-size:11px;'>"
            f"<thead><tr>{headers}</tr></thead>"
            f"<tbody><tr>{cells}</tr></tbody></table>"
        )
    display_tracking_table.short_description = "📅 Timeline การส่งมอบ"

    def save_formset(self, request, form, formset, change):
        formset.save()
        obj = formset.instance
        if formset.model == PurchasePaymentLog:
            from django.db.models import Sum
            paid = PurchasePaymentLog.objects.filter(purchase_order=obj).aggregate(Sum('amount'))['amount__sum'] or 0
            total = round_money(obj.grand_total)
            update_fields = ['payment_status']

            if paid <= 0:
                obj.payment_status = 'Unpaid'
            elif paid < total:
                obj.payment_status = 'Partial'
            else:
                obj.payment_status = 'Paid'
                latest = PurchasePaymentLog.objects.filter(purchase_order=obj).order_by('-payment_date').first()
                if latest:
                    obj.paid_date = latest.payment_date
                    update_fields.append('paid_date')

            obj.save(update_fields=update_fields)

    # ✅ 5. Actions: ขยับสถานะ Milestone แบบรวดเร็ว (ครบชุด)
    # จ่ายเงิน (Paid / Full Paid) ไม่มี action แล้ว — ขึ้นตามรายการจ่ายเงินใน A3 (บันทึกจ่ายครั้งแรก -> สถานะ Paid ให้เอง)
    actions = ['set_loaded', 'set_departed', 'set_arrived', 'set_received', 'set_closed', 'export_to_excel']

    @admin.action(description='📦 3. ขึ้นตู้แล้ว (Loaded)')
    def set_loaded(self, request, queryset):
        from django.utils import timezone
        count = 0
        for obj in queryset:
            obj.status = 'Loaded'
            obj.loaded_date = timezone.now().date()
            obj.save()
            count += 1
        self.message_user(request, f"✅ อัปเดต 'ขึ้นตู้แล้ว' {count} รายการ")

    @admin.action(description='🚢 4. ออกเดินทาง (Departed)')
    def set_departed(self, request, queryset):
        from django.utils import timezone
        count = 0
        for obj in queryset:
            obj.status = 'Departed'
            obj.departed_date = timezone.now().date()
            obj.save()
            count += 1
        self.message_user(request, f"✅ อัปเดต 'ออกเดินทางแล้ว' {count} รายการ")

    @admin.action(description='🏁 5. ถึงไทยแล้ว (Arrived)')
    def set_arrived(self, request, queryset):
        from django.utils import timezone
        count = 0
        for obj in queryset:
            obj.status = 'Arrived'
            obj.arrived_date = timezone.now().date()
            obj.save()
            count += 1
        self.message_user(request, f"✅ อัปเดต 'ถึงไทยแล้ว' {count} รายการ")

    @admin.action(description='🏢 6. ถึงโกดังแล้ว (Received)')
    def set_received(self, request, queryset):
        from django.utils import timezone
        count = 0
        for obj in queryset:
            obj.status = 'Received'
            obj.received_date = timezone.now().date()
            obj.save()
            count += 1
        self.message_user(request, f"✅ อัปเดต 'ถึงโกดังแล้ว' {count} รายการ")

    @admin.action(description='🔒 7. ปิดใบสั่งซื้อ (Closed/ซ่อนรายการ)')
    def set_closed(self, request, queryset):
        queryset.update(status='Closed')
        
class ConditionInline(UnfoldTabularInline):
    model = ContractCondition
    extra = 1
    autocomplete_fields = ['product', 'product_tag_link'] 
    extra = 1 # 🎯 ยิงบาร์โค้ดหาสินค้าได้เหมือนเดิม
    fields = ['type', 'period', 'product', 'product_tag_link', 'method', 'value']

class ContractUnpaidColumnsMixin(ColumnTotalsMixin):
    """A7/A8: ยอดตามสัญญาที่ยังไม่ได้จ่าย ดูคร่าวๆ ในหน้ารายการได้เลยไม่ต้องกดคำนวณ (contract_unpaid_summary)
    ติ๊กเลือกสัญญา -> กล่องสรุปยอดด้านบน (js/admin_sum_selected.js) เหมือนเมนูอื่น"""
    unpaid_columns = ('get_unpaid_not_due', 'get_unpaid_new', 'get_unpaid_pending', 'get_unpaid_total')

    class Media:
        js = ('js/admin_sum_selected.js',)

    @staticmethod
    def _unpaid(obj):
        if not hasattr(obj, '_unpaid_summary'):
            obj._unpaid_summary = contract_unpaid_summary(obj)
        return obj._unpaid_summary

    @staticmethod
    def _money_by_currency(totals):
        # บาทอย่างเดียว = ตัวเลขเฉยๆ, สกุลอื่นมี data-cur ให้กล่องสรุปรวมแยกสกุล
        totals = {c: v for c, v in totals.items() if v}
        if not totals:
            return '-'
        if list(totals) == ['THB']:
            return f"{totals['THB']:,.2f}"
        return format_html_join(mark_safe('<br>'), '<span data-cur="{}" data-sum="{}">{} {}</span>',
                                ((c, v, f"{v:,.2f}", c) for c, v in totals.items()))

    # ส่งของแล้ว (ขาย) / จ่ายบางงวดแล้ว (ซื้อ) แต่ใบสั่งขาย/ซื้อยังรับ/จ่ายเงินไม่ครบ = ยังสร้างใบสรุปไม่ได้
    # ไม่รวมใน "ค้างจ่ายรวม" (ยังไม่ถึงรอบ)
    @admin.display(description="ยังไม่ถึงกำหนด")
    def get_unpaid_not_due(self, obj):
        return self._money_by_currency(self._unpaid(obj)['not_due'])

    @admin.display(description="ยังไม่สรุป")
    def get_unpaid_new(self, obj):
        return self._money_by_currency(self._unpaid(obj)['new'])

    @admin.display(description="สรุปแล้ว รอจ่าย")
    def get_unpaid_pending(self, obj):
        return self._money_by_currency(self._unpaid(obj)['pending'])

    @admin.display(description="ค้างจ่ายรวม")
    def get_unpaid_total(self, obj):
        summary = self._unpaid(obj)
        total = dict(summary['new'])
        for c, v in summary['pending'].items():
            total[c] = total.get(c, Decimal(0)) + v
        return format_html('<b>{}</b>', self._money_by_currency(total))


@admin.register(SalesContract)
class SalesContractAdmin(ContractUnpaidColumnsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    list_display = ('contract_name', 'customer', 'start_date', 'end_date', 'is_active',
                    *ContractUnpaidColumnsMixin.unpaid_columns)
    search_fields = ('contract_name', 'customer__company_name')
    autocomplete_fields = ['customer']
    inlines = [ConditionInline]

    actions = ['calculate_pending_rebates', 'preview_not_due_rebates', 'export_to_excel']

    @admin.action(description="🔄 คำนวณสัญญาและสรุป")
    def calculate_pending_rebates(self, request, queryset):
        # นับเฉพาะใบสั่งขายที่รับเงินครบแล้ว — หน้าดูก่อนสร้าง ติ๊กเลือกทีละใบส่งของ (IV) เหมือน A8
        contracts = list(queryset.select_related('customer'))
        if 'apply' in request.POST:
            picks = {}
            for value in request.POST.getlist('pick'):
                try:
                    contract_id, cond_id, receipt_id = (int(x) for x in value.split(':'))
                except ValueError:
                    continue
                picks.setdefault(contract_id, set()).add((cond_id, receipt_id))
            if not picks:
                self.message_user(request, "ไม่ได้ติ๊กเลือกรายการที่จะจ่าย", messages.WARNING)
                return None
            created = added = skipped = 0
            for contract in contracts:
                if contract.pk not in picks:
                    continue
                c, a, k = create_sales_rebate_payouts(contract, picks[contract.pk])
                created, added, skipped = created + c, added + a, skipped + k
            self.message_user(request, _contract_payout_message("Rebate", created, added, skipped))
            return None
        return self._rebate_preview(request, contracts, waiting_mode=False)

    @admin.action(description="⏳ คำนวณสัญญาที่ยังไม่ถึงกำหนด")
    def preview_not_due_rebates(self, request, queryset):
        # ส่งของแล้วแต่ใบสั่งขายยังรับเงินไม่ครบ (รวมขายแฟคตอริ่งแล้ว) — ดูอย่างเดียว แยกจากหน้าสร้างใบสรุปไม่ให้รก
        return self._rebate_preview(request, list(queryset.select_related('customer')), waiting_mode=True)

    def _rebate_preview(self, request, contracts, waiting_mode):
        def decorate(contract, rows):
            for r in rows:
                cond = r['cond']
                r['pick'] = f"{contract.pk}:{cond.pk}:{r['receipt_id']}"
                r['so_url'] = reverse('admin:stocks_incomereport_change', args=[r['so'].pk])
                r['iv_url'] = (reverse('admin:stocks_salesreceipt_print', args=[r['receipt'].pk])
                               if r['receipt'] else '')
                r['rate_label'] = (f"{_plain_decimal(cond.value)}%" if cond.method == 'PERCENT_SALES'
                                   else f"{_plain_decimal(cond.value)} บาท/ชิ้น")
                # เงื่อนไขระบุสินค้า + ใบมีรายการเดียว = รวมบรรทัดเดียว (ชื่อสินค้าอยู่ในบรรทัดเงื่อนไขแล้ว)
                # กลุ่ม/ยอดรวม ไม่มีชื่อสินค้า -> แยกรายสินค้าเป็นบรรทัดย่อยเสมอ
                r['merged'] = bool(cond.product_id) and len(r['lines']) == 1
            return rows

        groups = []
        for contract in contracts:
            group = {'contract': contract, 'rows': [], 'no_condition': not contract.conditions.exists()}
            if waiting_mode:
                waiting = decorate(contract, sales_rebate_candidates(contract, fully_paid=False))
                group.update(waiting=waiting, waiting_total=sum((r['rebate'] for r in waiting), Decimal(0)),
                             notes=sales_rebate_notes(contract))
            else:
                group['rows'] = decorate(contract, sales_rebate_candidates(contract))
                if not group['rows']:
                    group['diagnosis'] = sales_rebate_diagnosis(contract)
            groups.append(group)
        return TemplateResponse(request, 'admin/stocks/salescontract/rebate_preview.html', {
            **self.admin_site.each_context(request),
            'title': "คำนวณสัญญาที่ยังไม่ถึงกำหนด" if waiting_mode else "คำนวณสัญญาและสรุป",
            'opts': self.model._meta, 'groups': groups, 'waiting_mode': waiting_mode,
            'has_rows': any(g['rows'] for g in groups),
            'selected_ids': [c.pk for c in contracts],
            'action_name': 'calculate_pending_rebates', 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })


def _contract_payout_message(label, created, added, skipped):
    msg = f"✅ สร้างใบสรุป {label} ใหม่ {created} รายการ (A6)"
    if added:
        msg += f", เพิ่มรายการใหม่เข้าใบเดิม (รอจ่าย) {added} รายการ"
    if skipped:
        msg += f" (ข้าม {skipped} รอบ: จ่ายไปแล้ว)"
    return msg


def _plain_decimal(value):
    """ค่าในช่องกรอก: ตัดศูนย์ท้าย (2.0000 -> 2, 33.5000 -> 33.5) ไม่มีคอมมา — ส่งกลับไปบันทึกได้ตรงๆ"""
    if value in (None, ''):
        return value
    text = f"{Decimal(value):f}"
    return text.rstrip('0').rstrip('.') if '.' in text else text


class PurchaseContractConditionForm(forms.ModelForm):
    class Meta:
        model = PurchaseContractCondition
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial['value'] = _plain_decimal(self.instance.value)


class PurchaseContractConditionInline(UnfoldTabularInline):
    model = PurchaseContractCondition
    form = PurchaseContractConditionForm
    extra = 1
    autocomplete_fields = ['product', 'product_tag_link']
    fields = ['type', 'period', 'product', 'product_tag_link', 'method', 'value', 'currency']


@admin.register(PurchaseContract)
class PurchaseContractAdmin(ContractUnpaidColumnsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    list_display = ('contract_name', 'supplier', 'start_date', 'end_date', 'is_active',
                    *ContractUnpaidColumnsMixin.unpaid_columns)
    list_filter = ('is_active',)
    search_fields = ('contract_name', 'supplier__company_name')
    autocomplete_fields = ['supplier']
    inlines = [PurchaseContractConditionInline]
    actions = ['calculate_commissions', 'preview_not_due_commissions', 'export_to_excel']

    @admin.action(description="🔄 คำนวณสัญญาและสรุป")
    def calculate_commissions(self, request, queryset):
        contracts = list(queryset.select_related('supplier'))
        if 'apply' in request.POST:
            # ติ๊กเลือกจ่ายทีละแถว (สัญญา:เงื่อนไข:ใบสั่งซื้อ) -> สร้างใบสรุปใน A6 เฉพาะที่ติ๊ก
            picks = {}
            for value in request.POST.getlist('pick'):
                try:
                    contract_id, cond_id, po_id = (int(x) for x in value.split(':'))
                except ValueError:
                    continue
                picks.setdefault(contract_id, set()).add((cond_id, po_id))
            if not picks:
                self.message_user(request, "ไม่ได้ติ๊กเลือกรายการที่จะจ่าย", messages.WARNING)
                return None
            created = added = skipped = 0
            for contract in contracts:
                if contract.pk not in picks:
                    continue
                c, a, k = create_purchase_commission_payouts(contract, picks[contract.pk])
                created, added, skipped = created + c, added + a, skipped + k
            self.message_user(request, _contract_payout_message("ค่าคอมฯ", created, added, skipped))
            return None
        return self._commission_preview(request, contracts, waiting_mode=False)

    @admin.action(description="⏳ คำนวณสัญญาที่ยังไม่ถึงกำหนด")
    def preview_not_due_commissions(self, request, queryset):
        # จ่ายบางงวดแล้วแต่ใบสั่งซื้อยังจ่ายไม่ครบ — ดูอย่างเดียว แยกจากหน้าสร้างใบสรุปไม่ให้รก
        return self._commission_preview(request, list(queryset.select_related('supplier')), waiting_mode=True)

    def _commission_preview(self, request, contracts, waiting_mode):
        def decorate(contract, rows):
            for r in rows:
                r['pick'] = f"{contract.pk}:{r['cond'].pk}:{r['po'].pk}"
                r['po_url'] = reverse('admin:stocks_financereport_change', args=[r['po'].pk])
                cond = r['cond']
                r['rate_label'] = (f"{_plain_decimal(cond.value)}%" if cond.method == 'PERCENT'
                                   else f"{_plain_decimal(cond.value)} {r['currency']}/ชิ้น")
                r['merged'] = bool(cond.product_id) and len(r['lines']) == 1  # เหมือน A7
            return rows

        groups = []
        for contract in contracts:
            group = {'contract': contract, 'rows': [], 'no_condition': not contract.conditions.exists()}
            if waiting_mode:
                waiting = decorate(contract, purchase_commission_candidates(contract, fully_paid=False))
                waiting_total = {}
                for r in waiting:
                    waiting_total[r['currency']] = waiting_total.get(r['currency'], Decimal(0)) + r['commission']
                group.update(waiting=waiting, waiting_total=waiting_total)
            else:
                group['rows'] = decorate(contract, purchase_commission_candidates(contract))
            groups.append(group)
        return TemplateResponse(request, 'admin/stocks/purchasecontract/commission_preview.html', {
            **self.admin_site.each_context(request),
            'title': "คำนวณสัญญาที่ยังไม่ถึงกำหนด" if waiting_mode else "คำนวณสัญญาและสรุป",
            'opts': self.model._meta, 'groups': groups, 'waiting_mode': waiting_mode,
            'has_rows': any(g['rows'] for g in groups),
            'selected_ids': [c.pk for c in contracts],
            'action_name': 'calculate_commissions', 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })


class RebatePayoutItemInline(UnfoldTabularInline):
    model = RebatePayoutItem
    extra = 0
    can_delete = True
    fields = ('get_product', 'shipped_date', 'get_qty', 'get_value', 'get_rebate')
    readonly_fields = ('get_product', 'get_qty', 'get_value', 'get_rebate')
    ordering = ('shipped_date',)

    def get_product(self, obj):
        return obj.delivery.product
    get_product.short_description = "สินค้า"

    def get_qty(self, obj):
        return obj.delivery.quantity_shipped
    get_qty.short_description = "จำนวน"

    def get_value(self, obj):
        return f"{obj.base_amount:,.2f}"
    get_value.short_description = "มูลค่า (บาท)"

    def get_rebate(self, obj):
        return f"{obj.commission_amount:,.2f}"
    get_rebate.short_description = "Rebate (บาท)"


class PurchaseCommissionItemInline(UnfoldTabularInline):
    model = PurchaseCommissionItem
    extra = 0
    fields = ('get_po', 'get_date', 'get_paid', 'base_amount', 'commission_amount')
    readonly_fields = fields
    verbose_name_plural = "รายการจ่ายเงินค่าสินค้าในรอบนี้"

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="ใบสั่งซื้อ")
    def get_po(self, obj):
        po = obj.payment.purchase_order
        return format_html('<a href="{}" target="_blank">{}</a>',
                           reverse('admin:stocks_financereport_change', args=[po.pk]), po.po_number)

    @admin.display(description="วันที่จ่าย")
    def get_date(self, obj):
        return obj.payment.payment_date.strftime('%d/%m/%Y')

    @admin.display(description="ยอดที่จ่าย (รวม VAT)")
    def get_paid(self, obj):
        p = obj.payment
        return f"{p.amount:,.2f} {p.purchase_order.currency}"


class RebatePayoutKindFilter(admin.SimpleListFilter):
    title = "ประเภทสัญญา"
    parameter_name = 'kind'

    def lookups(self, request, model_admin):
        return [('sale', "ขาย (Rebate)"), ('purchase', "ซื้อ (ค่าคอมฯ)"), ('manual', "สร้างเอง (A6)")]

    def queryset(self, request, queryset):
        if self.value() == 'sale':
            return queryset.filter(contract__isnull=False)
        if self.value() == 'purchase':
            return queryset.filter(purchase_contract__isnull=False)
        if self.value() == 'manual':
            return queryset.filter(contract__isnull=True, purchase_contract__isnull=True)
        return queryset


class RebatePayoutPaymentForm(forms.ModelForm):
    deduct_month = forms.DateField(
        label="หักรอบเดือน", required=False, input_formats=['%Y-%m', '%Y-%m-%d'],
        widget=forms.DateInput(attrs={'type': 'month'}, format='%Y-%m'),
        help_text="หักจากเงินลูกค้า: หักจากเงินเข้าของลูกค้าเดือนนี้ (แฟคตอริ่ง = หักจากส่วนที่เหลือที่โอนให้)")

    class Meta:
        model = RebatePayoutPayment
        fields = '__all__'
        widgets = {'paid_date': forms.DateInput(attrs=BOX_DATE_ATTRS, format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance._total_checked_by_formset = True  # ยอดรวมทุกงวดเช็คใน formset (แก้หลายแถวพร้อมกันได้)
        if self.instance.pk and self.instance.exchange_rate:
            self.initial['exchange_rate'] = _plain_decimal(self.instance.exchange_rate)


class RebatePayoutPaymentFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        total = sum((f.cleaned_data.get('amount') or 0 for f in self.forms
                     if f.cleaned_data and not f.cleaned_data.get('DELETE')), Decimal(0))
        limit = round_money(self.instance.rebate_amount or 0)
        if total > limit:
            raise ValidationError(f"ยอดงวดรวม {total:,.2f} เกินยอดของใบ {limit:,.2f}")


class RebatePayoutPaymentInline(UnfoldTabularInline):
    """A6 งวดจ่าย: 1 ใบจ่ายได้หลายงวด — จ่ายแยก (โอนออก) หรือ หักจากเงินลูกค้า (สัญญาขาย) ต่องวด"""
    model = RebatePayoutPayment
    form = RebatePayoutPaymentForm
    formset = RebatePayoutPaymentFormSet
    autocomplete_fields = ['bank_account']
    verbose_name = "งวดจ่าย"
    verbose_name_plural = "งวดจ่าย / หัก (จ่ายเป็นงวดได้ จนครบยอด)"

    def get_fields(self, request, obj=None):
        if obj is not None and obj.is_purchase:  # ค่าคอมฯ สัญญาซื้อ = จ่ายแยกเท่านั้น
            rate = ['exchange_rate'] if obj.currency != 'THB' else []
            return ['amount', 'paid_date', 'bank_account', *rate, 'ref']
        return ['method', 'amount', 'paid_date', 'paid_time', 'bank_account', 'deduct_month', 'ref']

    def get_extra(self, request, obj=None, **kwargs):
        return 1 if obj is not None and obj.outstanding > 0 else 0


@admin.register(PayoutCategory)
class PayoutCategoryAdmin(UnfoldModelAdmin):
    """ประเภทสัญญาของรายการที่สร้างเองใน A6 — เพิ่ม/แก้ชื่อ/ลบ จากไอคอนข้างช่องเลือกในหน้า A6 ได้เลย"""
    list_display = ('name',)
    search_fields = ('name',)

    def get_model_perms(self, request):
        return {}  # ไม่แสดงเป็นเมนูแยก (จัดการจากช่องเลือกในหน้า A6)


class ManualPayoutForm(forms.ModelForm):
    """A6 สร้างรายการเอง: ชื่อรายการ / ลูกค้า / ประเภทสัญญา / วันครบกำหนด / ยอดชำระ (ทศนิยม 4 ตำแหน่ง)"""
    rebate_amount = forms.DecimalField(
        label="ยอดชำระ", max_digits=18, decimal_places=4, min_value=Decimal('0.0001'),
        widget=forms.TextInput(attrs={'inputmode': 'decimal', 'placeholder': '0.0000',
                                      'class': ' '.join(INPUT_CLASSES), 'style': 'max-width:220px;'}),
        error_messages={'max_decimal_places': "ทศนิยมได้ไม่เกิน 4 ตำแหน่ง",
                        'max_digits': "ตัวเลขยาวเกินไป", 'invalid': "กรอกเป็นตัวเลข",
                        'min_value': "ยอดชำระต้องมากกว่า 0"})

    class Meta:
        model = RebatePayout
        fields = ['title', 'customer', 'category', 'payout_date', 'rebate_amount', 'ref_invoice']
        labels = {'payout_date': "วันครบกำหนดจ่ายเงิน"}
        widgets = {'payout_date': forms.DateInput(attrs=BOX_DATE_ATTRS, format='%Y-%m-%d')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('title', 'customer', 'category'):
            self.fields[name].required = True
        if not self.instance.pk:
            self.initial.setdefault('category', PayoutCategory.objects.order_by('id').values_list('pk', flat=True).first())
            self.initial.setdefault('payout_date', timezone.localdate())
        elif self.instance.rebate_amount is not None:
            self.initial['rebate_amount'] = _plain_decimal(self.instance.rebate_amount)

    def clean_rebate_amount(self):
        amount = self.cleaned_data['rebate_amount']
        if self.instance.pk:
            paid = self.instance.paid_total
            if amount is not None and round_money(amount) < round_money(paid):
                raise ValidationError(f"น้อยกว่ายอดที่ชำระไปแล้ว ({paid:,.2f})")
        return amount


class SeparatePayForm(PaymentDateForm):
    """A6 ชำระทั่วไป: สมุดบัญชี + วันที่ + เวลา"""
    payment_time = forms.TimeField(label="เวลา", required=False, input_formats=['%H:%M', '%H:%M:%S'],
                                   widget=forms.TimeInput(attrs={'type': 'time', 'class': ' '.join(INPUT_CLASSES),
                                                                 'style': 'max-width:160px;'}, format='%H:%M'))


@admin.register(RebatePayout)
class RebatePayoutAdmin(ExportToExcelMixin, UnfoldModelAdmin):
    actions = ['pay_separately', 'deduct_from_customer', 'export_to_excel']
    list_display = ('get_kind', 'get_contract', 'get_party', 'payout_date', 'get_commission', 'get_outstanding',
                    'get_status', 'get_method', 'period_start', 'period_end', 'get_total', 'currency', 'ref_invoice',
                    'get_doc_link')
    list_filter = (
        RebatePayoutKindFilter,
        ('status', MultipleChoicesDropdownFilter),
        ('contract__customer', AutocompleteSelectMultipleFilter),
        ('customer', AutocompleteSelectMultipleFilter),
        ('purchase_contract__supplier', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    search_fields = ('contract__contract_name', 'contract__customer__company_name', 'ref_invoice',
                     'purchase_contract__contract_name', 'purchase_contract__supplier__company_name',
                     'title', 'customer__company_name')
    list_display_links = ('get_contract',)
    ordering = ('-payout_date',)
    list_select_related = ('contract__customer', 'purchase_contract__supplier', 'customer', 'category')
    autocomplete_fields = ['customer']

    def get_form(self, request, obj=None, **kwargs):
        if obj is None or obj.is_manual:
            kwargs['form'] = ManualPayoutForm
        form = super().get_form(request, obj, **kwargs)
        widget = form.base_fields.get('customer') and form.base_fields['customer'].widget
        if widget is not None and hasattr(widget, 'can_add_related'):
            widget.can_add_related = widget.can_change_related = False  # เลือกจากลูกค้าที่มี (ผูกบัญชี/รอบชำระ)
        return form

    def save_model(self, request, obj, form, change):
        if obj.is_manual:  # ไม่มีช่วงยอดสะสม — ใช้วันครบกำหนด (ช่องบังคับในตาราง)
            obj.period_start = obj.period_end = obj.payout_date
        super().save_model(request, obj, form, change)
        if change and obj.is_manual:
            obj.refresh_status()

    def get_fields(self, request, obj=None):
        if obj is None:
            return ['title', 'customer', 'category', 'payout_date', 'rebate_amount', 'ref_invoice']
        if obj.is_manual:
            return ['title', 'customer', 'category', 'payout_date', 'rebate_amount', 'ref_invoice',
                    'get_outstanding', 'get_status']
        head = ['purchase_contract', 'purchase_order_link'] if obj and obj.is_purchase else ['contract', 'sales_receipt_link']
        # ยอดเงินในหน้าใบก็กดดูได้ว่ามาจาก PO/IV ไหน (เหมือนหน้ารายการ) — จ่าย/หัก กรอกในตารางงวดด้านล่าง
        return head + ['period_start', 'period_end', 'payout_date', 'get_total', 'get_commission',
                       'get_outstanding', 'currency', 'get_status', 'ref_invoice']

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        if obj.is_manual:
            return ('get_outstanding', 'get_status')
        return ('contract', 'purchase_contract', 'purchase_order_link', 'sales_receipt_link', 'period_start', 'period_end',
                'get_total', 'get_commission', 'get_outstanding', 'currency', 'get_status')

    def get_inlines(self, request, obj):
        if obj is None:
            return []
        if obj.is_manual:
            return [RebatePayoutPaymentInline]
        items = PurchaseCommissionItemInline if obj.is_purchase else RebatePayoutItemInline
        return [RebatePayoutPaymentInline, items]

    def get_formset_kwargs(self, request, obj, inline, prefix):
        kwargs = super().get_formset_kwargs(request, obj, inline, prefix)
        if isinstance(inline, RebatePayoutPaymentInline) and request.method != 'POST':
            # แถวว่างใหม่ = ยอดคงค้าง (ไม่แตะ = ไม่บันทึก)
            kwargs['initial'] = [{'amount': obj.outstanding, 'paid_date': timezone.localdate()}]
        return kwargs

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('installments')

    @admin.display(description="คงค้าง")
    def get_outstanding(self, obj):
        paid = sum((i.amount for i in obj.installments.all()), Decimal(0))
        left = max(round_money((obj.rebate_amount or 0) - paid), Decimal(0))
        return f"{left:,.2f}"

    # สัญญาขาย/ซื้อ สร้างจาก action ใน A7/A8 — ปุ่มเพิ่มในหน้านี้ = รายการที่สร้างเอง (ส่งเสริมการขาย/สินค้าใหม่/อื่นๆ)

    def _installment_action(self, request, queryset, method):
        """สร้างงวดจ่ายให้หลายใบพร้อมกัน — ยอดต่อใบแก้ได้ (ค่าเริ่มต้น = ยอดคงค้าง, ว่าง/0 = ไม่ทำใบนั้น)
        SEPARATE = จ่ายแยก (เลือกสมุดบัญชี/วันที่) | DEDUCT = หักจากเงินลูกค้า (เลือกรอบเดือน, สัญญาขายเท่านั้น)"""
        payouts = list(queryset.select_related('contract__customer', 'purchase_contract__supplier', 'customer',
                                               'category').order_by('payout_date', 'id'))
        rows, skipped = [], []
        for p in payouts:
            p.outstanding_value = p.outstanding
            if p.outstanding_value <= 0:
                skipped.append((p, "จ่ายครบแล้ว"))
            elif method == 'DEDUCT' and p.sales_customer is None:
                skipped.append((p, "สัญญาซื้อ/ไม่มีลูกค้า — ชำระตามกำหนดไม่ได้"))
            elif method == 'SEPARATE' and p.currency != 'THB':
                skipped.append((p, f"สกุล {p.currency} — จ่ายในหน้าใบ (กรอก ExRate)"))
            else:
                rows.append(p)
        posted = 'apply' in request.POST
        form = ((DeductMonthForm if method == 'DEDUCT' else SeparatePayForm)(request.POST if posted else None))
        amount_errors = _read_amount_inputs(request, rows)
        if posted and form.is_valid() and not amount_errors:
            todo = [p for p in rows if p.receive_amount > 0]
            if not todo:
                self.message_user(request, "ไม่มีใบที่ต้องจ่าย", messages.WARNING)
                return None
            data = form.cleaned_data
            # ชำระทั่วไปหลายรายการ = จ่ายก้อนเดียว: รายการเดินบัญชีรวม 1 แถว (กดยอดดูรายละเอียดราย สัญญา/รายการ)
            batch_ref = uuid.uuid4().hex[:16] if method == 'SEPARATE' and len(todo) > 1 else ''
            with transaction.atomic():
                for p in todo:
                    inst = RebatePayoutPayment(payout=p, method=method, amount=p.receive_amount, batch_ref=batch_ref)
                    if method == 'DEDUCT':
                        inst.deduct_month = data['month']
                    else:
                        inst.paid_date, inst.bank_account = data['payment_date'], data.get('bank_account')
                        inst.paid_time = data.get('payment_time')
                    inst.save()
            total = sum((p.receive_amount for p in todo), Decimal(0))
            where = (f"ชำระตามกำหนด รอบ {thai_month_label(data['month'])}" if method == 'DEDUCT'
                     else "ชำระทั่วไป")
            msg = f"{where} {len(todo)} ใบ รวม {total:,.2f}"
            if len(payouts) > len(todo):
                msg += f" (ข้าม {len(payouts) - len(todo)} ใบ)"
            self.message_user(request, msg, messages.SUCCESS)
            return None
        action = 'deduct_from_customer' if method == 'DEDUCT' else 'pay_separately'
        return TemplateResponse(request, 'admin/stocks/rebatepayout/installment.html', {
            **self.admin_site.each_context(request),
            'title': ("ชำระตามกำหนด (รวมกับยอดรับชำระของรอบที่เลือก)" if method == 'DEDUCT'
                      else "ชำระทั่วไป (จ่ายจากบัญชี)"),
            'is_deduct': method == 'DEDUCT', 'opts': self.model._meta, 'form': form,
            'rows': rows, 'skipped': skipped, 'amount_errors': amount_errors,
            'total_outstanding': sum((p.outstanding for p in rows), Decimal(0)),
            'total': sum((p.receive_amount for p in rows if not p.amount_error), Decimal(0)),
            'selected_ids': [p.pk for p in payouts],
            'action_name': action, 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })

    @admin.action(description="💸 ชำระทั่วไป (เลือกบัญชี วันที่ เวลา)")
    def pay_separately(self, request, queryset):
        return self._installment_action(request, queryset, 'SEPARATE')

    @admin.action(description="📅 ชำระตามกำหนด (เลือกรอบชำระ — รวมกับยอดรับชำระของลูกค้า)")
    def deduct_from_customer(self, request, queryset):
        return self._installment_action(request, queryset, 'DEDUCT')

    @admin.display(description="Status", ordering='status')
    def get_status(self, obj):
        # งวดล่าสุดสั้นๆ ใต้สถานะ: หัก พ.ย. 2569 / จ่าย 05/12/2569
        notes = []
        for i in list(obj.installments.all())[-3:]:
            if i.method == 'DEDUCT' and i.deduct_month:
                notes.append(f"หัก {thai_month_label(i.deduct_month)} {i.amount:,.2f}")
            elif i.paid_date:
                at = f" {i.paid_time:%H:%M}" if i.paid_time else ''
                notes.append(f"จ่าย {i.paid_date:%d/%m/%Y}{at} {i.amount:,.2f}")
        if not notes:
            return obj.get_status_display()
        return format_html('{}<br><small style="color:#2563eb">{}</small>', obj.get_status_display(),
                           format_html_join(mark_safe('<br>'), '{}', ((n,) for n in notes)))

    @admin.display(description="วิธีการชำระ")
    def get_method(self, obj):
        methods = []
        for i in obj.installments.all():
            label = "ตามกำหนดชำระ" if i.method == 'DEDUCT' else "ทั่วไป"
            if label not in methods:
                methods.append(label)
        return ' + '.join(methods) or '-'

    @admin.display(description="ประเภท")
    def get_kind(self, obj):
        if obj.is_manual:
            return format_html('<span style="color:{};font-weight:600;">{}</span>', '#9333ea',
                               obj.category.name if obj.category_id else "สร้างเอง")
        if obj.is_purchase:
            return format_html('<span style="color:{};font-weight:600;">{}</span>', '#16a34a', "ซื้อ")
        return format_html('<span style="color:{};font-weight:600;">{}</span>', '#2563eb', "ขาย")

    @admin.display(description="ชื่อสัญญา/รายการ")
    def get_contract(self, obj):
        return obj.display_name

    @admin.display(description="ลูกค้า/ผู้จำหน่าย")
    def get_party(self, obj):
        return obj.party_name

    def _detail_anchor(self, obj, value):
        # แค่ตัวเลข (คอมมาคั่นหลักพัน 2 ตำแหน่ง) — สกุลเงินอยู่คอลัมน์ของตัวเอง, Export Excel ได้เป็นตัวเลข
        url = reverse('admin:stocks_rebatepayout_detail', args=[obj.pk])
        return format_html('<a href="{}" target="_blank" title="ดูว่ามาจาก PO/IV ไหน" '
                           'style="text-decoration:underline dotted;">{}</a>', url, f"{value:,.2f}")

    @admin.display(description="ยอดซื้อ/ขาย (ก่อน VAT)", ordering='total_sales_amount')
    def get_total(self, obj):
        return self._detail_anchor(obj, obj.total_sales_amount)

    @admin.display(description="ค่าคอมฯ/Rebate", ordering='rebate_amount')
    def get_commission(self, obj):
        return self._detail_anchor(obj, obj.rebate_amount)

    @admin.display(description="ใบสั่งซื้อ")
    def purchase_order_link(self, obj):
        if not obj.purchase_order_id:
            return '-'
        return format_html('<a href="{}" target="_blank">{}</a>',
                           reverse('admin:stocks_financereport_change', args=[obj.purchase_order_id]),
                           obj.purchase_order.po_number)

    @admin.display(description="")
    def get_doc_link(self, obj):
        # ใบสรุป (ดูอย่างเดียว) ว่ามาจาก PO/IV ไหน — เปิดหน้าต่างใหม่ เหมือนลิงก์เอกสารใน M1
        url = reverse('admin:stocks_rebatepayout_detail', args=[obj.pk])
        return format_html('<a href="{}" target="_blank" title="ดูใบสรุป (ดูอย่างเดียว)">📄 ใบสรุป</a>', url)

    @admin.display(description="ใบส่งของ")
    def sales_receipt_link(self, obj):
        if not obj.sales_receipt_id:
            return '-'
        return format_html('<a href="{}" target="_blank">{}</a>',
                           reverse('admin:stocks_salesreceipt_print', args=[obj.sales_receipt_id]),
                           obj.sales_receipt.receipt_number)

    def get_urls(self):
        return [path('<int:pk>/detail/', self.admin_site.admin_view(self.detail_view),
                     name='stocks_rebatepayout_detail')] + super().get_urls()

    @staticmethod
    def _purchase_docs(payout):
        """ฝั่งซื้อ: 1 แถวต่อใบสั่งซื้อ (รวมทุกรายการจ่ายในรอบ) + รายสินค้าตามสัดส่วนยอดจ่าย"""
        cond = payout.purchase_condition
        docs = {}
        for item in payout.purchase_items.select_related('payment__purchase_order__supplier'):
            log = item.payment
            po = log.purchase_order
            doc = docs.setdefault(po.pk, {
                'doc': po.po_number, 'url': reverse('admin:stocks_financereport_change', args=[po.pk]),
                'dates': [], 'base': Decimal(0), 'commission': Decimal(0), 'products': {}})
            doc['dates'].append(log.payment_date)
            doc['base'] += item.base_amount
            doc['commission'] += item.commission_amount
            for line in (cond.payment_lines(log)[1] if cond else []):
                row = doc['products'].setdefault(line['product'].pk, {
                    'name': str(line['product']), 'qty': Decimal(0), 'base': Decimal(0), 'commission': Decimal(0)})
                row['qty'] += line['qty']
                row['base'] += line['base']
                row['commission'] += line['commission']
        return list(docs.values())

    @staticmethod
    def _sales_docs(payout):
        """ฝั่งขาย: 1 แถวต่อใบ IV (รอบส่งของ) + รายสินค้า"""
        receipts = {}
        docs = {}
        for item in payout.items.select_related('delivery__product', 'delivery__sales_order'):
            d = item.delivery
            day = _delivery_local_date(d.shipped_date)
            key = (d.sales_order_id, day)
            if key not in receipts:
                receipts[key] = SalesReceipt.objects.filter(sales_order_id=d.sales_order_id, shipped_date=day,
                                                            is_cancelled=False).first()
            rc = receipts[key]
            doc = docs.setdefault(key, {
                'doc': rc.receipt_number if rc else d.sales_order.so_number,
                'url': (reverse('admin:stocks_salesinvoice_change', args=[rc.pk]) if rc
                        else reverse('admin:stocks_incomereport_change', args=[d.sales_order_id])),
                'dates': [day], 'base': Decimal(0), 'commission': Decimal(0), 'products': {}})
            doc['base'] += item.base_amount
            doc['commission'] += item.commission_amount
            name = str(d.product) + (" (ลดหนี้)" if d.credit_note_item_id else "")
            row = doc['products'].setdefault((d.product_id, bool(d.credit_note_item_id)), {
                'name': name, 'qty': Decimal(0), 'base': Decimal(0), 'commission': Decimal(0)})
            row['qty'] += d.quantity_shipped
            row['base'] += item.base_amount
            row['commission'] += item.commission_amount
        return sorted(docs.values(), key=lambda x: x['dates'][0])

    def detail_view(self, request, pk):
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        payout = (RebatePayout.objects.select_related('contract__customer', 'purchase_contract__supplier',
                                                      'purchase_condition', 'sales_condition').filter(pk=pk).first())
        if payout is None:
            raise Http404("ไม่พบรายการ (อาจถูกลบไปแล้ว)")
        docs = self._purchase_docs(payout) if payout.is_purchase else self._sales_docs(payout)
        for doc in docs:
            dates = sorted(set(doc['dates']))
            doc['date_label'] = ', '.join(x.strftime('%d/%m/%Y') for x in dates)
            doc['products'] = list(doc['products'].values())
            for row in doc['products']:
                row['percent'] = (row['commission'] / row['base'] * 100) if row['base'] else Decimal(0)
            doc['percent'] = (doc['commission'] / doc['base'] * 100) if doc['base'] else Decimal(0)
        contract = payout.purchase_contract or payout.contract
        cond = payout.purchase_condition
        if cond:
            condition = (f"{cond.get_type_display()} · {cond.get_period_display()} · {cond.get_method_display()} "
                         f"{cost_str(cond.value)} · สกุล{cond.get_currency_display()}")
        else:
            # ฝั่งขาย: ใบเดียวอาจมีหลายเงื่อนไข (แต่ละแถวจำเงื่อนไขของตัวเอง) — แสดงทุกเงื่อนไขที่ใช้
            conds = list(ContractCondition.objects.filter(
                pk__in=payout.items.exclude(condition=None).values('condition_id')).select_related('product', 'product_tag_link'))
            if not conds and payout.sales_condition:
                conds = [payout.sales_condition]
            condition = ' | '.join(
                f"{c.get_type_display()}{' ' + str(c.product or c.product_tag_link) if (c.product_id or c.product_tag_link_id) else ''}"
                f" · {c.get_method_display()} {cost_str(c.value)}" for c in conds)
        return TemplateResponse(request, 'admin/stocks/rebatepayout/detail.html', {
            **self.admin_site.each_context(request),
            'title': ("ค่าคอมฯ ตามสัญญาซื้อ" if payout.is_purchase else "Rebate ตามสัญญาขาย") + f" — {payout.display_name}",
            'opts': self.model._meta, 'payout': payout, 'docs': docs,
            'doc_label': "ใบสั่งซื้อ (PO)" if payout.is_purchase else "ใบกำกับ (IV)",
            'condition': condition,
            'currency': '' if payout.currency == 'THB' else payout.currency,
            'total_base': sum((d['base'] for d in docs), Decimal(0)),
            'total_commission': sum((d['commission'] for d in docs), Decimal(0)),
            'change_url': reverse('admin:stocks_rebatepayout_change', args=[payout.pk]),
        })


# ============================================================
# B5. ใบเสนอราคาซื้อ (Purchase Quotation)
# ============================================================
class PurchaseQuotationItemInline(UnfoldTabularInline):
    model = PurchaseQuotationItem
    autocomplete_fields = ['product']
    extra = 1
    fields = ['product', 'current_price_display', 'new_price']
    readonly_fields = ['current_price_display']

    def current_price_display(self, obj):
        if not (obj and obj.pk and obj.product_id and obj.quotation_id):
            return '-'
        ps = ProductSupplier.objects.filter(
            product_id=obj.product_id, supplier_id=obj.quotation.supplier_id
        ).first()
        return ps.latest_buy_price if ps and ps.latest_buy_price else 0
    current_price_display.short_description = "ราคาปัจจุบัน (Supplier)"


@admin.register(PurchaseQuotation)
class PurchaseQuotationAdmin(UnfoldModelAdmin):
    list_display = ('pq_number', 'supplier', 'quote_date', 'item_count', 'created_by')
    list_filter = (
        ('supplier', AutocompleteSelectMultipleFilter),
        ('quote_date', DjangoDateRangeFilter),
    )
    list_filter_submit = True
    search_fields = ('pq_number', 'supplier__company_name', 'items__product__name')
    readonly_fields = ('created_by',)
    inlines = [PurchaseQuotationItemInline]
    actions = ['sync_to_supplier_price']

    class Media:
        js = ('js/quotation_price_autofill.js',)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('items')

    def item_count(self, obj):
        return obj.items.count()
    item_count.short_description = "จำนวนรายการ"

    def save_model(self, request, obj, form, change):
        if not obj.pk and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description="💰 อัพเดทราคาสัญญาซื้อ (ลงในราคา Supplier)")
    def sync_to_supplier_price(self, request, queryset):
        created, updated = 0, 0
        for quotation in queryset.prefetch_related('items__product'):
            for item in quotation.items.all():
                obj, is_created = ProductSupplier.objects.get_or_create(
                    product=item.product,
                    supplier=quotation.supplier,
                    defaults={'latest_buy_price': item.new_price},
                )
                if is_created:
                    created += 1
                else:
                    obj.latest_buy_price = item.new_price
                    obj.save(update_fields=['latest_buy_price'])
                    updated += 1
        self.message_user(
            request,
            f"อัพเดทราคาสัญญาซื้อสำเร็จ — เพิ่มใหม่ {created} รายการ, อัพเดทราคา {updated} รายการ"
        )


# ============================================================
# B6. ใบเสนอราคาขาย (Sales Quotation)
# ============================================================
class SalesQuotationItemInline(UnfoldTabularInline):
    model = SalesQuotationItem
    autocomplete_fields = ['product', 'barcode']
    extra = 1
    fields = ['product', 'barcode', 'current_price_display', 'new_price']
    readonly_fields = ['current_price_display']

    def current_price_display(self, obj):
        if not (obj and obj.pk and obj.product_id and obj.quotation_id):
            return '-'
        contract = CustomerProductContract.objects.filter(
            customer_id=obj.quotation.customer_id, product_id=obj.product_id
        ).first()
        return contract.contract_price if contract and contract.contract_price else 0
    current_price_display.short_description = "ราคาปัจจุบัน (Contract)"


@admin.register(SalesQuotation)
class SalesQuotationAdmin(UnfoldModelAdmin):
    list_display = ('sq_number', 'customer', 'quote_date', 'item_count', 'created_by')
    list_filter = (
        ('customer', AutocompleteSelectMultipleFilter),
        ('quote_date', DjangoDateRangeFilter),
    )
    list_filter_submit = True
    search_fields = ('sq_number', 'customer__company_name', 'items__product__name')
    readonly_fields = ('created_by',)
    inlines = [SalesQuotationItemInline]
    actions = ['sync_to_customer_contract']

    class Media:
        js = ('js/quotation_price_autofill.js', 'js/product_barcode_sync.js')

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('items')

    def item_count(self, obj):
        return obj.items.count()
    item_count.short_description = "จำนวนรายการ"

    def save_model(self, request, obj, form, change):
        if not obj.pk and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description="💰 อัพเดทราคาสัญญาขาย (ลงในสัญญาลูกค้า)")
    def sync_to_customer_contract(self, request, queryset):
        created, updated = 0, 0
        for quotation in queryset.prefetch_related('items__product', 'items__barcode'):
            for item in quotation.items.all():
                contract = CustomerProductContract.objects.filter(
                    customer=quotation.customer,
                    product=item.product,
                ).first()
                if contract:
                    contract.contract_price = item.new_price
                    contract.save(update_fields=['contract_price'])
                    updated += 1
                else:
                    barcode = item.barcode or item.product.barcodes.first()
                    CustomerProductContract.objects.create(
                        customer=quotation.customer,
                        product=item.product,
                        barcode=barcode,
                        contract_price=item.new_price,
                    )
                    created += 1
        self.message_user(
            request,
            f"อัพเดทราคาสัญญาขายสำเร็จ — เพิ่มใหม่ {created} รายการ, อัพเดทราคา {updated} รายการ"
        )
    actions = ['export_to_excel']


# ── A9. ใบลดหนี้ (Credit Note) ────────────────────────────────────────────────
# เลือกใบกำกับภาษี/ใบส่งของ (IV) -> ตารางรายการด้านล่างโหลดสินค้าในใบนั้นให้ทันที (หน้าเดียว)
# พิมพ์ชื่อ/บาร์โค้ดเลือกสินค้า กรอกจำนวนที่ลดหนี้ -> บันทึก
# ระบบสร้างแถวรับคืน (SalesDeliveryLog ติดลบ) ให้ — สต็อก/DC/Rebate/ยอดสัญญาปรับตามเอง

def _cn_item_label(si):
    code = si.barcode_obj.code if si.barcode_obj else '-'
    unit = (si.barcode_obj.unit_name if si.barcode_obj else None) or 'ชิ้น'
    return f"{code} | {si.product.name if si.product else '-'} ({unit})"


def _receipt_credit_items(receipt):
    """สินค้าในใบกำกับ (IV) ใบนี้ -> [{'si', 'label', 'price', 'qty'}] (qty = จำนวนในใบ หน่วยบาร์โค้ด)
    รวม log ส่งของของรอบนั้น (ใบสั่งขาย + วันที่) ต่อบาร์โค้ด แล้วผูกกลับไปที่ SalesItem ตามตรรกะเดียวกับ
    SalesDeliveryLog.save()"""
    if receipt is None:
        return []
    so_items = list(SalesItem.objects.filter(sales_order_id=receipt.sales_order_id)
                    .select_related('barcode_obj', 'product').order_by('id'))
    logs = (SalesDeliveryLog.objects.filter(sales_order_id=receipt.sales_order_id, credit_note_item__isnull=True)
            .annotate(_d=TruncDate('shipped_date')).filter(_d=receipt.shipped_date))
    result = {}
    for log in logs:
        si = next((i for i in so_items if i.product_id == log.product_id and i.barcode_obj_id == log.barcode_obj_id), None) \
            or next((i for i in so_items if i.product_id == log.product_id), None)
        if si is None:
            continue
        row = result.setdefault(si.pk, {'si': si, 'label': _cn_item_label(si),
                                        'price': si.sale_price or Decimal('0'), 'qty': 0})
        row['qty'] += log.quantity_shipped
    return list(result.values())


class CreditNoteItemForm(forms.ModelForm):
    item_search = forms.CharField(
        label="สินค้า (พิมพ์ชื่อหรือบาร์โค้ด)",
        widget=forms.TextInput(attrs={'list': 'cn-item-options', 'class': 'cn-item-search',
                                      'autocomplete': 'off', 'style': 'width:340px;'}))
    _receipt_id = None

    class Meta:
        model = CreditNoteItem
        fields = ('quantity',)
        widgets = {'quantity': forms.NumberInput(attrs={'class': 'cn-qty', 'min': 1, 'style': 'width:100px;'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.sales_item_id:
            self.fields['item_search'].initial = _cn_item_label(self.instance.sales_item)

    def clean(self):
        data = super().clean()
        text = (data.get('item_search') or '').strip()
        if not text:
            return data
        receipt = SalesReceipt.objects.filter(pk=self._receipt_id).first() if self._receipt_id else None
        if receipt is None:
            self.add_error('item_search', "กรุณาเลือกใบกำกับภาษี/ใบส่งของก่อน")
            return data
        rows = _receipt_credit_items(receipt)
        code = text.split('|')[0].strip()
        match = [r for r in rows if r['si'].barcode_obj and r['si'].barcode_obj.code == code]
        if not match:
            match = [r for r in rows if r['si'].product and text.lower() in r['si'].product.name.lower()]
            if len(match) > 1:
                self.add_error('item_search', "พบหลายรายการ — กรุณาเลือกจากรายการที่แสดง")
                return data
        if not match:
            self.add_error('item_search', f"ไม่พบสินค้านี้ในใบ {receipt.receipt_number}")
            return data
        row = match[0]

        qty = data.get('quantity')
        if qty:
            credited = (CreditNoteItem.objects
                        .filter(sales_item=row['si'], credit_note__receipt=receipt)
                        .exclude(pk=self.instance.pk).aggregate(t=Sum('quantity'))['t'] or 0)
            max_qty = row['qty'] - credited
            if qty > max_qty:
                self.add_error('quantity', f"ลดหนี้ได้ไม่เกิน {max_qty:,} (ในใบ {row['qty']:,}, "
                                           f"ลดหนี้ไปแล้ว {credited:,})")
        self.instance.sales_item = row['si']
        return data


class CreditNoteItemInline(UnfoldTabularInline):
    model = CreditNoteItem
    form = CreditNoteItemForm
    extra = 3
    fields = ('item_search', 'get_unit_price', 'get_invoice_qty', 'get_invoice_total',
              'quantity', 'get_amount', 'get_vat', 'get_total')
    readonly_fields = ('get_unit_price', 'get_invoice_qty', 'get_invoice_total',
                       'get_amount', 'get_vat', 'get_total')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'sales_item__barcode_obj', 'sales_item__product', 'credit_note__sales_order', 'credit_note__receipt')

    def get_formset(self, request, obj=None, **kwargs):
        # หน้าเพิ่ม: ใบกำกับยังไม่ถูกบันทึก -> อ่านค่าที่เลือกมาจากฟอร์มหลัก (POST) ใช้ตรวจรายการสินค้า
        receipt_id = obj.receipt_id if obj else (request.POST.get('receipt') or None)
        kwargs['form'] = type('CreditNoteItemForm', (CreditNoteItemForm,), {'_receipt_id': receipt_id})
        return super().get_formset(request, obj, **kwargs)

    def _vat_p(self, obj):
        return (obj.credit_note.sales_order.vat_percent or Decimal('0')) if obj and obj.pk else Decimal('0')

    def _invoice_qty(self, obj):
        rows = _receipt_credit_items(obj.credit_note.receipt)
        return next((r['qty'] for r in rows if r['si'].pk == obj.sales_item_id), 0)

    @admin.display(description="ราคาขาย")
    def get_unit_price(self, obj):
        return f"{obj.unit_price:,.2f}" if obj and obj.pk else '-'

    @admin.display(description="จำนวนในใบ")
    def get_invoice_qty(self, obj):
        return f"{self._invoice_qty(obj):,}" if obj and obj.pk else '-'

    @admin.display(description="ยอดในใบ")
    def get_invoice_total(self, obj):
        return f"{self._invoice_qty(obj) * obj.unit_price:,.2f}" if obj and obj.pk else '-'

    @admin.display(description="มูลค่า")
    def get_amount(self, obj):
        return f"{obj.amount:,.2f}" if obj and obj.pk else '-'

    @admin.display(description="VAT")
    def get_vat(self, obj):
        return f"{obj.amount * self._vat_p(obj) / 100:,.2f}" if obj and obj.pk else '-'

    @admin.display(description="มูลค่ารวม VAT")
    def get_total(self, obj):
        return f"{obj.amount * (1 + self._vat_p(obj) / 100):,.2f}" if obj and obj.pk else '-'


def _cn_receipt_payload(receipt):
    """ข้อมูลให้ JS: รายการสินค้าในใบกำกับ + % VAT"""
    return {
        'vat': float(receipt.sales_order.vat_percent or 0),
        'items': {r['label']: {'price': float(r['price']), 'qty': r['qty']} for r in _receipt_credit_items(receipt)},
    }


class CreditNoteForm(forms.ModelForm):
    """ใบลดหนี้: เลือกเดือนที่ให้หักจากยอดชำระของลูกค้า (12 เดือน: ย้อนหลัง 6 ถึงล่วงหน้า 5 จากเดือนปัจจุบัน)"""
    deduct_month = forms.TypedChoiceField(
        label="หักจากยอดชำระเดือน", coerce=datetime.date.fromisoformat, widget=box_select(200),
        help_text="ใบที่ขายแฟคตอริ่ง: แฟคตอริ่งหักยอดใบลดหนี้จากส่วนที่เหลือที่ลูกค้าจ่ายในเดือนนี้ "
                  "(แสดงใน \"รายการเอกสาร\" ของบัญชีแฟคตอริ่ง)")

    class Meta:
        model = CreditNote
        fields = ('receipt', 'doc_date', 'deduct_month', 'reason', 'notes')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        this_month = timezone.localdate().replace(day=1)
        months = [add_months(this_month, k, 1) for k in range(-6, 6)]
        current = self.instance.deduct_month if self.instance.pk else None
        if current and current not in months:
            months = sorted(months + [current])  # ใบเก่าที่เลือกเดือนนอกช่วงไว้ — ยังเห็นค่าเดิม
        self.fields['deduct_month'].choices = [(m.isoformat(), thai_month_label(m)) for m in months]
        self.initial['deduct_month'] = (current or this_month).isoformat()


@admin.register(CreditNote)
class CreditNoteAdmin(UnfoldModelAdmin):
    form = CreditNoteForm
    list_display = ('cn_number', 'get_doc_date', 'get_receipt_number', 'get_customer', 'reason',
                    'get_deduct_month', 'get_subtotal', 'get_vat', 'get_total')
    list_filter = (
        ('doc_date', DjangoDateRangeFilter),
        ('sales_order__customer', AutocompleteSelectMultipleFilter),
    )
    list_filter_submit = True
    search_fields = ('cn_number', 'receipt__receipt_number', 'sales_order__so_number',
                     'sales_order__customer__company_name', 'items__sales_item__product__name',
                     'items__sales_item__barcode_obj__code')
    date_hierarchy = 'doc_date'
    autocomplete_fields = ['receipt']
    inlines = [CreditNoteItemInline]

    class Media:
        js = ('js/credit_note_inline.js',)

    def get_urls(self):
        custom = [
            path('receipt-items/<int:receipt_id>/', self.admin_site.admin_view(self.receipt_items_view),
                 name='stocks_creditnote_receipt_items'),
        ]
        return custom + super().get_urls()

    def receipt_items_view(self, request, receipt_id):
        from django.http import JsonResponse
        receipt = SalesReceipt.objects.select_related('sales_order').filter(pk=receipt_id).first()
        if receipt is None or not self.has_view_or_change_permission(request):
            return JsonResponse({'vat': 0, 'items': {}})
        return JsonResponse(_cn_receipt_payload(receipt))

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('receipt', 'sales_order', 'sales_order__customer')

    def get_fields(self, request, obj=None):
        if obj is None:
            return ('receipt', 'doc_date', 'deduct_month', 'reason', 'notes')
        return ('cn_number', 'get_receipt_link', 'doc_date', 'deduct_month', 'reason', 'notes',
                'subtotal', 'vat_amount', 'grand_total', 'created_by')

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        return ('cn_number', 'get_receipt_link', 'subtotal', 'vat_amount', 'grand_total', 'created_by')

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        for item in obj.items.select_related('sales_item'):
            item.sync_delivery_log()  # เผื่อแก้วันที่ใบลดหนี้ -> วันที่แถวรับคืนตาม
        obj.recalc_totals()

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        response = super().render_change_form(request, context, add, change, form_url, obj)
        # หน้าแก้ไข: ใส่รายการสินค้าของใบกำกับไว้เลย / หน้าเพิ่ม: JS โหลดผ่าน receipt-items/ ตอนเลือกใบ
        payload = _cn_receipt_payload(obj.receipt) if obj and obj.receipt_id else {'vat': 0, 'items': {}}
        options = ''.join(format_html('<option value="{}"></option>', label) for label in payload['items'])
        data = json.dumps({**payload, 'items_url': reverse('admin:stocks_creditnote_receipt_items', args=[0])})
        data = data.replace('</', '<\\/')
        html = (f'<datalist id="cn-item-options">{options}</datalist>'
                f'<script>window.CN_DATA={data};</script>')
        response.render()
        response.content = response.content.replace(b'</body>', html.encode() + b'</body>', 1)
        return response

    @admin.display(description="ใบกำกับภาษี/ใบส่งของ")
    def get_receipt_link(self, obj):
        c = obj.sales_order.customer
        if not obj.receipt_id:
            return f"{obj.sales_order.so_number} — {c.company_name if c else '-'}"
        url = reverse('admin:stocks_salesinvoice_change', args=[obj.receipt_id])
        return format_html('<a href="{}" target="_blank">{}</a> ({}) — {}', url, obj.receipt.receipt_number,
                           obj.sales_order.so_number, c.company_name if c else '-')

    @admin.display(description="วันที่", ordering='doc_date')
    def get_doc_date(self, obj):
        return obj.doc_date.strftime('%d/%m/%Y')

    @admin.display(description="หักเดือน", ordering='deduct_month')
    def get_deduct_month(self, obj):
        return thai_month_label(obj.deduct_month) if obj.deduct_month else '-'

    @admin.display(description="ใบกำกับ", ordering='receipt__receipt_number')
    def get_receipt_number(self, obj):
        return obj.receipt.receipt_number if obj.receipt_id else '-'

    @admin.display(description="ลูกค้า", ordering='sales_order__customer__company_name')
    def get_customer(self, obj):
        c = obj.sales_order.customer
        return c.company_name if c else '-'

    @admin.display(description="มูลค่า", ordering='subtotal')
    def get_subtotal(self, obj):
        return f"{obj.subtotal:,.2f}"

    @admin.display(description="VAT", ordering='vat_amount')
    def get_vat(self, obj):
        return f"{obj.vat_amount:,.2f}"

    @admin.display(description="รวม", ordering='grand_total')
    def get_total(self, obj):
        return format_html('<b>{}</b>', f"{obj.grand_total:,.2f}")


# ============================================================
# M. การเงิน: สมุดบัญชี + รายการเดินบัญชี
# ============================================================
MONEY = DecimalField(max_digits=18, decimal_places=4)


def _money_html(value, color=None):
    text = f"{value:,.2f}"
    return format_html('<span style="color:{}">{}</span>', color, text) if color else text


class FactoringWhtForm(forms.Form):
    """เลือกเอกสารรับซื้อหนี้ที่แฟคตอริ่งคืนภาษีหัก ณ ที่จ่าย (ต่อบัญชีแฟคตอริ่ง 1 ช่อง)"""

    def __init__(self, *args, accounts=(), **kwargs):
        super().__init__(*args, **kwargs)
        for account in accounts:
            docs = factoring_documents(account)
            self.fields[f'target_{account.pk}'] = forms.TypedChoiceField(
                label=f"ใส่เข้าเอกสาร ({account.name})", coerce=datetime.date.fromisoformat, widget=box_select(360),
                choices=[(d['date'].isoformat(),
                          f"รับซื้อหนี้ {d['date']:%d/%m/%Y} — ยอดโอน {d['net']:,.2f}"
                          + (f" (มีภาษีคืนแล้ว {d['wht']:,.2f})" if d['wht'] else '')) for d in docs])


@admin.action(description="🧾 คำนวณภาษีหัก ณ ที่จ่าย (แฟคตอริ่ง)")
def factoring_wht_action(modeladmin, request, queryset):
    """ภาษีหัก ณ ที่จ่ายที่ยังค้างคืนของบัญชีแฟคตอริ่งที่เลือก -> เลือกเอกสารที่แฟคตอริ่งคืนให้ แล้วใส่ยอด + เคลียร์ค้าง"""
    accounts = list(queryset.filter(account_type='FACTORING').order_by('name'))
    if not accounts:
        modeladmin.message_user(request, "เลือกบัญชีแฟคตอริ่งอย่างน้อย 1 บัญชี", messages.WARNING)
        return None
    pending = {a.pk: factoring_wht_pending(a) for a in accounts}
    totals = {a.pk: sum((r['wht'] for r in pending[a.pk]), Decimal(0)) for a in accounts}
    with_tax = [a for a in accounts if totals[a.pk] > 0]
    form = FactoringWhtForm(request.POST if 'apply' in request.POST else None, accounts=with_tax)
    if 'apply' in request.POST and form.is_valid():
        for a in with_tax:
            day = form.cleaned_data[f'target_{a.pk}']
            amount, count = apply_factoring_wht(a, day)
            if amount:
                modeladmin.message_user(
                    request, f"{a.name}: ใส่ภาษีหัก ณ ที่จ่าย {amount:,.2f} เข้าเอกสาร {day:%d/%m/%Y} "
                             f"(เคลียร์ {count} เอกสาร ภาษีค้าง = 0)", messages.SUCCESS)
        return None
    rows = [{'account': a, 'pending': pending[a.pk], 'total': totals[a.pk],
             'field': form[f'target_{a.pk}'] if totals[a.pk] > 0 else None} for a in accounts]
    return TemplateResponse(request, 'admin/stocks/bankaccount/factoring_wht.html', {
        **modeladmin.admin_site.each_context(request),
        'title': "คำนวณภาษีหัก ณ ที่จ่าย (แฟคตอริ่ง)", 'opts': modeladmin.model._meta, 'rows': rows,
        'can_apply': bool(with_tax), 'selected_ids': [a.pk for a in accounts],
        'action_name': 'factoring_wht_action', 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
    })


@admin.register(BankAccount)
class BankAccountAdmin(UnfoldModelAdmin):
    actions = [factoring_wht_action]
    list_display = ('get_name', 'account_type', 'bank_name', 'account_number', 'get_opening',
                    'get_balance', 'get_type_detail', 'is_active', 'get_ledger_link')
    list_filter = ('account_type', 'is_active')
    search_fields = ('name', 'bank_name', 'account_number')
    autocomplete_fields = ['linked_account']
    # ชื่อบัญชีไม่ต้องกดเรียง — บัญชีหลักอยู่บรรทัดแรกเสมอ (ดู get_changelist) และมี "(หลัก)" ต่อท้ายชื่อ
    sortable_by = ('account_type', 'bank_name', 'account_number', 'get_opening', 'get_balance', 'is_active')
    fieldsets = (
        (None, {'fields': ('name', 'account_type', 'bank_name', 'branch', 'account_number',
                           'opening_balance', 'opening_date', 'is_default', 'is_active', 'notes')}),
        ("บัญชีเครดิต", {'fields': ('credit_limit', 'due_day', 'overdue_interest_rate')}),
        ("บัญชีแฟคตอริ่ง", {'fields': ('linked_account', 'advance_percent',
                                     ('factoring_fee_percent', 'factoring_fee_minimum'),
                                     'factoring_interest_rate', 'factoring_interest_timing',
                                     'factoring_wht_percent', 'settle_business_days', 'factoring_doc_form')}),
    )

    class Media:
        js = ('js/bank_account_type.js',)

    def get_changelist(self, request, **kwargs):
        base = super().get_changelist(request, **kwargs)

        class DefaultFirstChangeList(base):
            def get_ordering(self, request, queryset):
                # กดเรียงคอลัมน์ไหน (มาก->น้อย / น้อย->มาก) บัญชีหลักก็อยู่บรรทัดแรก
                rest = [o for o in super().get_ordering(request, queryset)
                        if str(o).lstrip('-') != 'is_default']
                return ['-is_default'] + rest

        return DefaultFirstChangeList

    def get_queryset(self, request):
        # ยอดคงเหลือ ณ วันนี้ — รายการวันที่ล่วงหน้ายังไม่นับ (ตรงกับหน้า M2 ที่ซ่อนรายการล่วงหน้า)
        moved = (BankTransaction.objects
                 .filter(bank_account=OuterRef('pk'), txn_date__gte=OuterRef('opening_date'),
                         txn_date__lte=timezone.localdate())
                 .values('bank_account').annotate(s=Sum('amount')).values('s'))
        return super().get_queryset(request).select_related('linked_account').annotate(
            balance=ExpressionWrapper(F('opening_balance') + Coalesce(Subquery(moved, output_field=MONEY),
                                                                     Value(0, output_field=MONEY)),
                                      output_field=MONEY))

    def get_search_results(self, request, queryset, search_term):
        queryset, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        # ช่องพิมพ์ค้นหาในหน้ารับ/จ่ายเงิน (autocomplete) แสดงเฉพาะบัญชีที่ยังใช้งาน
        if request.path.endswith('/autocomplete/'):
            queryset = queryset.filter(is_active=True)
        return queryset, may_have_duplicates

    @admin.display(description="ชื่อบัญชี")
    def get_name(self, obj):
        return f"{obj.name} (หลัก)" if obj.is_default else obj.name

    @admin.display(description="ยอดยกมา", ordering='opening_balance')
    def get_opening(self, obj):
        return f"{obj.opening_balance:,.2f} ({obj.opening_date:%d/%m/%Y})"

    @admin.display(description="ยอดคงเหลือ", ordering='balance')
    def get_balance(self, obj):
        return format_html('<b>{}</b>', _money_html(obj.balance, '#dc2626' if obj.balance < 0 else None))

    @admin.display(description="รายละเอียด")
    def get_type_detail(self, obj):
        if obj.account_type == 'CREDIT':
            limit = obj.credit_limit or 0
            nxt = obj.next_due_date()
            return format_html('วงเงิน {} · คงเหลือ <b>{}</b><br>ครบกำหนด {} · เกินกำหนด {}%',
                               f"{limit:,.2f}", f"{limit + obj.balance:,.2f}",
                               nxt.strftime('%d/%m/%Y') if nxt else '-',
                               f"{(obj.overdue_interest_rate or Decimal(0)).normalize():f}")
        if obj.account_type == 'FACTORING':
            return format_html('ผูก {} · เบิก {}% · ค่าธรรมเนียม {}%{} · ดอก {}%/ปี ({})',
                               obj.linked_account.name if obj.linked_account_id else '⚠️ ยังไม่ผูก',
                               f"{(obj.advance_percent or Decimal(0)).normalize():f}",
                               f"{(obj.factoring_fee_percent or Decimal(0)).normalize():f}",
                               f" (ขั้นต่ำ {obj.factoring_fee_minimum:,.2f}/ลูกหนี้)" if obj.factoring_fee_minimum else '',
                               f"{(obj.factoring_interest_rate or Decimal(0)).normalize():f}",
                               'หักภายหลัง' if obj.factoring_interest_timing == 'LATER' else 'หักทันที')
        return ''

    @admin.display(description="")
    def get_ledger_link(self, obj):
        # บัญชีแฟคตอริ่ง: รายการเดินบัญชีกรองเองในหน้า M2 ได้ -> ช่องนี้เป็นเอกสารรับซื้อหนี้แทน (เปิดหน้าต่างใหม่)
        if obj.account_type == 'FACTORING':
            url = reverse('admin:stocks_bankaccount_factoring_docs', args=[obj.pk])
            return format_html('<a href="{}" target="_blank">📄 รายการเอกสาร</a>', url)
        url = reverse('admin:stocks_banktransaction_changelist') + f'?{BankTxnAccountFilter.parameter_name}={obj.pk}'
        return format_html('<a href="{}">📒 รายการเดินบัญชี</a>', url)

    def get_urls(self):
        return [
            path('<int:object_id>/factoring-docs/', self.admin_site.admin_view(self.factoring_docs_view),
                 name='stocks_bankaccount_factoring_docs'),
            path('<int:object_id>/factoring-docs/<str:day>/', self.admin_site.admin_view(self.factoring_doc_view),
                 name='stocks_bankaccount_factoring_doc'),
            path('<int:object_id>/factoring-settle/<str:day>/',
                 self.admin_site.admin_view(self.factoring_settle_view), name='stocks_bankaccount_factoring_settle'),
            path('<int:object_id>/factoring-deduct/<int:customer_id>/<str:month>/<str:kind>/',
                 self.admin_site.admin_view(self.factoring_deduct_view), name='stocks_bankaccount_factoring_deduct'),
        ] + super().get_urls()

    def _factoring_account(self, request, object_id):
        from django.http import Http404
        if not self.has_view_permission(request):
            raise PermissionDenied
        account = BankAccount.objects.select_related('linked_account').filter(
            pk=object_id, account_type='FACTORING').first()
        if account is None:
            raise Http404("ไม่พบบัญชีแฟคตอริ่ง")
        return account

    def factoring_docs_view(self, request, object_id):
        """รายการเอกสารรับซื้อหนี้ของบัญชีแฟคตอริ่ง (1 ฉบับต่อวันเงินเบิกเข้า) เรียงใหม่ -> เก่า"""
        account = self._factoring_account(request, object_id)
        # เอกสารรับซื้อหนี้ + ใบแจ้งรายละเอียดการชำระหนี้ เรียงตามวันที่ใหม่ -> เก่า
        # ใบลดหนี้ที่หักแล้วอยู่ในใบแจ้งการชำระหนี้ — แสดงแยกเฉพาะใบที่เดือนที่เลือกไม่มียอดให้หัก
        entries = [{'kind': 'DOC', **d} for d in factoring_documents(account)]
        entries += [{'kind': 'SETTLE', **factoring_settlement(account, day)}
                    for day in factoring_settlement_days(account)]
        entries += [{'kind': 'CN', **e} for e in factoring_cn_entries(account) if not e['deducted']]
        order = {'SETTLE': 0, 'DOC': 1, 'CN': 2}
        entries.sort(key=lambda e: (e['date'], -order[e['kind']]), reverse=True)
        for e in entries:
            if e['kind'] == 'CN':
                e['month_label'] = thai_month_label(e['month'])
        return TemplateResponse(request, 'admin/factoring_doc_list.html', {
            'account': account, 'docs': entries, 'today': timezone.localdate(),
            'title': f"รายการเอกสาร {account.name}",
        })

    def factoring_settle_view(self, request, object_id, day):
        """ใบแจ้งรายละเอียดการชำระหนี้: ส่วนที่เหลือที่แฟคตอริ่งโอนให้วันนี้ (ลูกค้าจ่ายเข้าแฟคตอริ่งแล้ว)"""
        from django.http import Http404
        account = self._factoring_account(request, object_id)
        try:
            day = datetime.date.fromisoformat(day)
        except ValueError:
            raise Http404("วันที่ไม่ถูกต้อง")
        doc = factoring_settlement(account, day)
        if doc is None:
            raise Http404("ไม่มีเอกสารวันนี้")
        for b in doc['batches']:
            for d in b.get('deductions', []):
                d['html'] = self._deduction_links(account, day, d)
        from django.conf import settings
        form = (account.factoring_doc_form or 'AIRA').lower()
        return TemplateResponse(
            request, [f'admin/factoring_settle_{form}.html', 'admin/factoring_settle_aira.html'], {
                'account': account, 'linked': account.linked_account, 'doc': doc,
                'company_name': settings.COMPANY_NAME, 'company_address': settings.COMPANY_ADDRESS,
                'title': f"ใบแจ้งรายละเอียดการชำระหนี้ {account.name} {day:%d/%m/%Y}",
            })

    DEDUCT_KIND_LABELS = {'DC': 'DC', 'REBATE': 'Rebate'}

    def _deduction_links(self, account, day, d):
        """คำอธิบายก้อนหัก DC/Rebate: ตัวเลข "DC x" / "Rebate y" กดดูราย IV ที่เป็นที่มาของยอด"""
        from django.utils.html import escape
        from django.utils.safestring import mark_safe
        text = str(escape(d['description']))
        if not d.get('month') or not d.get('customer_id'):
            return mark_safe(text)
        for kind, amount in factoring_deduction_kind_totals(d['customer_id'], d['month']).items():
            token = f"{self.DEDUCT_KIND_LABELS[kind]} {amount:,.2f}"
            if token not in text:
                continue
            url = reverse('admin:stocks_bankaccount_factoring_deduct',
                          args=[account.pk, d['customer_id'], d['month'].isoformat(), kind]) + f'?day={day.isoformat()}'
            label, number = token.split(' ', 1)
            text = text.replace(token, f'{label} <a class="drill" href="{url}">{number}</a>', 1)
        return mark_safe(text)

    def factoring_deduct_view(self, request, object_id, customer_id, month, kind):
        """ที่มาของยอดหัก DC/Rebate (ก้อนรวมในใบแจ้งรายละเอียดการชำระหนี้): รายการ IV ของรอบเดือน — พิมพ์ได้"""
        from django.http import Http404
        account = self._factoring_account(request, object_id)
        if kind not in self.DEDUCT_KIND_LABELS:
            raise Http404("ประเภทไม่ถูกต้อง")
        try:
            month = datetime.date.fromisoformat(month).replace(day=1)
            day = datetime.date.fromisoformat(request.GET['day']) if request.GET.get('day') else None
        except ValueError:
            raise Http404("วันที่ไม่ถูกต้อง")
        customer = Customer.objects.filter(pk=customer_id).first()
        if customer is None:
            raise Http404("ไม่พบลูกค้า")
        label = self.DEDUCT_KIND_LABELS[kind]
        can_edit = self.has_change_permission(request)
        adj_form = forms.Form(request.POST or None)
        adj_form.fields['adjustment'] = forms.DecimalField(
            label=f"ปรับยอด {label}", required=False, max_digits=18, decimal_places=4,
            help_text="+ หักเพิ่ม / - หักน้อยลง · ว่างหรือ 0 = ไม่ปรับ")
        if request.method == 'POST':
            if not can_edit:
                raise PermissionDenied
            if adj_form.is_valid():
                amount = adj_form.cleaned_data['adjustment'] or Decimal(0)
                set_deduction_adjustment(customer_id, month, kind, amount)
                self.message_user(request, f"บันทึกปรับยอด {label} {amount:+,.2f} แล้ว" if amount
                                  else f"ล้างยอดปรับ {label} แล้ว")
                return HttpResponseRedirect(request.get_full_path())
        adjustment = DeductionAdjustment.objects.filter(customer_id=customer_id, month=month, kind=kind).first()
        if request.method != 'POST':
            adj_form.initial['adjustment'] = format(adjustment.amount.normalize(), 'f') if adjustment else None
        detail = factoring_deduction_detail(customer_id, month, kind)
        adj_amount = adjustment.amount if adjustment else Decimal(0)
        from django.conf import settings
        form = (account.factoring_doc_form or 'AIRA').lower()
        return TemplateResponse(
            request, [f'admin/factoring_deduct_{form}.html', 'admin/factoring_deduct_aira.html'], {
                'account': account, 'customer': customer, 'month': month, 'kind_label': label, 'detail': detail,
                'adj_form': adj_form, 'adj_amount': adj_amount, 'net': detail['total'] + adj_amount,
                'can_edit': can_edit,
                'day': day, 'company_name': settings.COMPANY_NAME, 'company_address': settings.COMPANY_ADDRESS,
                'back_url': reverse('admin:stocks_bankaccount_factoring_settle', args=[account.pk, day.isoformat()])
                            if day else reverse('admin:stocks_bankaccount_factoring_docs', args=[account.pk]),
                'title': f"รายละเอียดหัก {label} {customer.company_name} รอบ {month:%m/%Y}",
            })

    def factoring_doc_view(self, request, object_id, day):
        from django.http import Http404
        account = self._factoring_account(request, object_id)
        try:
            day = datetime.date.fromisoformat(day)
        except ValueError:
            raise Http404("วันที่ไม่ถูกต้อง")
        if request.method == 'POST' and self.has_change_permission(request):
            # แก้ภาษีหัก ณ ที่จ่ายของเอกสารนี้เอง -> ยอดรับโอนเข้าบัญชีที่ผูกคำนวณใหม่
            # ว่าง = ยกเลิก: เอกสารที่เคยเคลียร์ด้วยเอกสารนี้กลับเป็นภาษีค้าง
            text = (request.POST.get('wht_amount') or '').replace(',', '').strip()
            try:
                value = Decimal(text) if text else None
                if value is not None and (value < 0 or not value.is_finite() or value >= Decimal('1e14')):
                    raise ValueError
            except (ValueError, ArithmeticError):
                self.message_user(request, "ภาษีหัก ณ ที่จ่าย: กรอกตัวเลข 0 ขึ้นไป", messages.ERROR)
            else:
                adj, _ = FactoringDocAdjustment.objects.update_or_create(bank_account=account, doc_date=day,
                                                                         defaults={'wht_amount': value})
                if value is None:
                    adj.wht_cleared_docs.update(wht_cleared_by=None)
                rebuild_factoring_transfers()
            return HttpResponseRedirect(request.path)
        doc = factoring_document(account, day)
        if doc is None:
            raise Http404("ไม่มีเอกสารวันนี้")
        from django.conf import settings
        from .utils import thai_baht_text
        # แต่ละแฟคตอริ่งมีฟอร์มของตัวเอง: templates/admin/factoring_doc_<ฟอร์ม>.html (ตอนนี้มีแบบไอร่า)
        form = (account.factoring_doc_form or 'AIRA').lower()
        return TemplateResponse(request, [f'admin/factoring_doc_{form}.html', 'admin/factoring_doc_aira.html'], {
            'account': account, 'linked': account.linked_account, 'doc': doc,
            'can_edit': self.has_change_permission(request), 'messages': messages.get_messages(request),
            'amount_words': thai_baht_text(doc['net']), 'company_name': settings.COMPANY_NAME,
            'company_address': settings.COMPANY_ADDRESS,
            'title': f"เอกสารรับซื้อหนี้ {account.name} {day:%d/%m/%Y}",
        })


class AssignBankAccountForm(forms.Form):
    bank_account = forms.ModelChoiceField(label="ย้ายไปสมุดบัญชี", queryset=BankAccount.objects.filter(is_active=True))


class ManualBankTransactionForm(forms.ModelForm):
    """รายการที่บันทึกเอง (ค่าแรง, เงินเดือน, ค่าเช่า ...) — กรอกยอดเป็นบวก แล้วเลือกเงินเข้า/เงินออก"""
    direction = forms.ChoiceField(label="ประเภท", choices=[('OUT', 'เงินออก (จ่าย)'), ('IN', 'เงินเข้า (รับ)')],
                                  initial='OUT', widget=UnfoldAdminRadioSelectWidget)
    transfer_account = forms.ModelChoiceField(
        label="โอนไป/รับจากบัญชี", required=False, queryset=BankAccount.objects.filter(is_active=True),
        help_text="ถ้าเป็นการโอนระหว่างบัญชี (เช่น โอนชดเชยยอดติดลบในบัญชีแฟคตอริ่ง) เลือกบัญชีอีกฝั่ง "
                  "ระบบจะลงรายการฝั่งนั้นให้เอง")

    class Meta:
        model = BankTransaction
        fields = ('bank_account', 'txn_date', 'direction', 'amount', 'charge_fee', 'transfer_account', 'category',
                  'reference', 'party', 'description')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['amount'].label = "จำนวนเงิน"
        self.fields['charge_fee'].required = False
        self.fields['charge_fee'].help_text = ("ว่าง/0 = ไม่มี — มียอดจะลงเป็นเงินออกอีกบรรทัด "
                                               "(เงินเข้าโดนหัก / เงินออกจ่ายเพิ่ม)")
        self.initial['charge_fee'] = round_money(self.instance.charge_fee)  # แสดง 0.00
        self.fields['bank_account'].required = True
        if self.instance.pk and self.instance.amount is not None:
            self.initial['direction'] = 'IN' if self.instance.amount > 0 else 'OUT'
            self.initial['amount'] = abs(self.instance.amount)
            mirror = BankTransaction.objects.filter(transfer_peer=self.instance).first()
            if mirror:
                self.initial['transfer_account'] = mirror.bank_account_id

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount <= 0:
            raise ValidationError("กรอกจำนวนเงินมากกว่า 0 (เลือกเงินเข้า/เงินออกที่ช่องประเภท)")
        return amount

    def clean_charge_fee(self):
        fee = self.cleaned_data.get('charge_fee') or Decimal(0)
        if fee < 0:
            raise ValidationError("ติดลบไม่ได้")
        if fee != fee.quantize(Decimal('0.01')):
            raise ValidationError("ทศนิยมได้ 2 ตำแหน่ง")
        return fee

    def clean(self):
        cleaned = super().clean()
        amount = cleaned.get('amount')
        if amount is not None and cleaned.get('direction') == 'OUT':
            cleaned['amount'] = -amount
        other = cleaned.get('transfer_account')
        if other and other == cleaned.get('bank_account'):
            self.add_error('transfer_account', "ต้องเป็นคนละบัญชีกับสมุดบัญชีด้านบน")
        return cleaned


class BankTxnPeriodFilter(admin.SimpleListFilter):
    """รายการเดินบัญชี: ค่าเริ่มต้นแสดงถึงวันนี้ — รายการลงวันที่ล่วงหน้า (เช่น ส่วนที่เหลือแฟคตอริ่ง) ซ่อนไว้จนถึงวัน"""
    title = "ช่วงรายการ"
    parameter_name = 'period'

    def lookups(self, request, model_admin):
        return [('future', 'เฉพาะรายการล่วงหน้า'), ('all', 'ทั้งหมด (รวมล่วงหน้า)')]

    def choices(self, changelist):
        yield {'selected': self.value() is None, 'display': 'ถึงวันนี้',
               'query_string': changelist.get_query_string(remove=[self.parameter_name])}
        for lookup, title in self.lookup_choices:
            yield {'selected': self.value() == lookup, 'display': title,
                   'query_string': changelist.get_query_string({self.parameter_name: lookup})}

    def queryset(self, request, queryset):
        today = timezone.localdate()
        # รายการก่อนวันยอดยกมาของสมุด (เช่น ขายแฟคตอริ่งย้อนหลัง เงินเบิกเข้าก่อนยกยอด) รวมอยู่ในยอดยกมาแล้ว -> ไม่แสดง
        queryset = queryset.exclude(bank_account__isnull=False, txn_date__lt=F('bank_account__opening_date'))
        if self.value() == 'future':
            return queryset.filter(txn_date__gt=today)
        if self.value() == 'all':
            return queryset
        return queryset.filter(txn_date__lte=today)


def unassigned_txn_q():
    """รายการที่ยังไม่ระบุสมุดบัญชี — นับเฉพาะที่เกิดตั้งแต่วันยอดยกมา (เร็วสุดของบัญชีที่ใช้งาน)
    รายการก่อนหน้านั้นรวมอยู่ในยอดยกมาแล้ว ไม่ต้องระบุบัญชี"""
    start = BankAccount.objects.filter(is_active=True).aggregate(d=models.Min('opening_date'))['d']
    q = Q(bank_account__isnull=True)
    return q & Q(txn_date__gte=start) if start else q


class BankTxnAccountFilter(admin.SimpleListFilter):
    """รายการเดินบัญชี: ดูทีละสมุดบัญชี (ไม่มี "ทั้งหมด") ค่าเริ่มต้น = บัญชีหลัก — ยอดคงเหลือคิดต่อบัญชี จึงอ่านต่อกันได้"""
    title = "สมุดบัญชี"
    parameter_name = 'account'

    def lookups(self, request, model_admin):
        rows = [(str(a.pk), a.name) for a in BankAccount.objects.order_by('-is_default', '-is_active', 'name')]
        return rows + [('none', 'ยังไม่ระบุสมุดบัญชี')]

    @staticmethod
    def selected_value(value):
        value = value or ''
        if value == 'none' or value.isdigit():
            return value
        return str(default_bank_account_id() or '')

    def _selected(self):
        return self.selected_value(self.value())

    def choices(self, changelist):
        selected = self._selected()
        for lookup, title in self.lookup_choices:
            yield {'selected': selected == lookup, 'display': title,
                   'query_string': changelist.get_query_string({self.parameter_name: lookup})}

    def queryset(self, request, queryset):
        selected = self._selected()
        if selected == 'none':
            return queryset.filter(unassigned_txn_q())
        if selected.isdigit():
            return queryset.filter(bank_account_id=int(selected))
        return queryset


@admin.register(BankTransaction)
class BankTransactionAdmin(ColumnTotalsMixin, ExportToExcelMixin, UnfoldModelAdmin):
    list_display = ('get_date', 'bank_account', 'source_type', 'category', 'get_reference', 'get_party', 'get_description',
                    'get_in', 'get_out', 'get_balance')
    list_display_links = ('get_date',)
    list_filter = (
        BankTxnAccountFilter,
        BankTxnPeriodFilter,
        ('txn_date', DjangoDateRangeFilter),
        'source_type',
        'category',
    )
    list_filter_submit = True
    search_fields = ('reference', 'party', 'description', 'category__name')
    autocomplete_fields = ['bank_account', 'category']
    list_before_template = 'admin/stocks/banktransaction/summary.html'
    # ใหม่ -> เก่า ลำดับเดียวกับที่คิดยอดคงเหลือ (วันที่ -> เลขอ้างอิง -> เลขแถว) อ่านจากล่างขึ้นบนได้ต่อกันทุกบรรทัด
    ordering = ('-txn_date', '-reference', '-id')
    actions = ['assign_bank_account', 'cancel_factoring_sale', 'export_to_excel']
    source_fields = ('source_type', 'get_source_link', 'bank_account', 'txn_date', 'amount', 'reference', 'party',
                     'description')

    class Media:
        js = ('js/admin_sum_selected.js', 'js/amount_comma_preview.js', 'js/text_suggest.js', 'js/bank_party_suggest.js')

    def party_suggest_view(self, request):
        # ช่อง บริษัท/บุคคล: รายชื่อที่เคยพิมพ์ (รายการบันทึกเอง) เรียงแบบช่อง URL ของ browser — ใช้บ่อย+ล่าสุดขึ้นก่อน
        # POST hide=<ชื่อ> = กด x ลบชื่อออกจากรายการแนะนำ (ถ้าบันทึกชื่อนี้อีกภายหลังจะกลับมาขึ้นเอง)
        from django.http import JsonResponse
        from django.db.models import Count
        if not self.has_view_or_change_permission(request):
            return JsonResponse({'error': 'forbidden'}, status=403)
        if request.method == 'POST':
            name = (request.POST.get('hide') or '').strip()
            if name:
                BankPartyHidden.objects.update_or_create(name=name, defaults={'hidden_at': timezone.now()})
            return JsonResponse({'ok': True})
        hidden = dict(BankPartyHidden.objects.values_list('name', 'hidden_at'))
        now = timezone.now()
        rows = []
        for r in (BankTransaction.objects.filter(source_type='MANUAL').exclude(party='')
                  .values('party').annotate(n=Count('id'), last=Max('created_at'))):
            name = r['party'].strip()
            if not name or (name in hidden and r['last'] <= hidden[name]):
                continue
            # frecency: จำนวนครั้งที่ใช้ ลดน้ำหนักตามอายุครั้งล่าสุด (ครึ่งหนึ่งทุก ~30 วัน)
            age_days = max((now - r['last']).total_seconds() / 86400, 0)
            rows.append((r['n'] * 0.5 ** (age_days / 30), name))
        rows.sort(reverse=True)
        names = list(dict.fromkeys(name for _, name in rows))[:200]
        return JsonResponse({'names': names})

    def fast_column_totals(self, queryset, fields):
        # กล่องสรุปยอด: เงินเข้า/เงินออก รวมด้วย DB ทีเดียว
        result = queryset.order_by().aggregate(i=Sum('amount', filter=Q(amount__gt=0)),
                                               o=Sum('amount', filter=Q(amount__lt=0)))
        return {'get_in': result['i'] or Decimal(0), 'get_out': -(result['o'] or Decimal(0))}

    def get_form(self, request, obj=None, **kwargs):
        if obj is None or obj.source_type == 'MANUAL':
            kwargs['form'] = ManualBankTransactionForm
        return super().get_form(request, obj, **kwargs)

    def get_queryset(self, request):
        # ยอดคงเหลือหลังรายการ = ยอดยกมา + ผลรวมรายการของบัญชีเดียวกัน (ตั้งแต่วันยอดยกมา) จนถึงแถวนี้
        # คิดจากทั้งบัญชีเสมอ ไม่ขึ้นกับตัวกรองในหน้า list
        prior = (BankTransaction.objects
                 .filter(bank_account=OuterRef('bank_account'),
                         txn_date__gte=OuterRef('bank_account__opening_date'))
                 # ลำดับเดียวกับหน้า list: วันที่ -> เลขอ้างอิง (เลข IV ในสมุดแฟคตอริ่ง) -> เลขแถว
                 .filter(Q(txn_date__lt=OuterRef('txn_date'))
                         | Q(txn_date=OuterRef('txn_date'), reference__lt=OuterRef('reference'))
                         | Q(txn_date=OuterRef('txn_date'), reference=OuterRef('reference'), id__lte=OuterRef('id')))
                 .values('bank_account').annotate(s=Sum('amount')).values('s'))
        return super().get_queryset(request).select_related(
            'bank_account', 'category', 'sales_payment', 'purchase_payment', 'loan_installment',
            'factoring_payment', 'loan_drawdown', 'charge_parent').annotate(
            running_balance=ExpressionWrapper(
                F('bank_account__opening_balance') + Coalesce(Subquery(prior, output_field=MONEY),
                                                             Value(0, output_field=MONEY)),
                output_field=MONEY))

    def get_fields(self, request, obj=None):
        if obj and obj.source_type != 'MANUAL':
            return self.source_fields
        return ManualBankTransactionForm.Meta.fields

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.source_type != 'MANUAL':
            # รายการจากเอกสารต้นทาง: แก้ได้แค่ "สมุดบัญชี" (ส่งกลับไปที่ต้นทางด้วย) ที่เหลือแก้ที่ต้นทาง
            # แถวเงินกู้: สมุดบัญชียึดตามหน้า M3 จึงแก้ที่นี่ไม่ได้
            if obj.is_account_locked:
                return self.source_fields
            return tuple(f for f in self.source_fields if f != 'bank_account')
        return ()

    def has_delete_permission(self, request, obj=None):
        # ห้ามลบแถวจากเอกสารต้นทาง "จากหน้า M2" เท่านั้น — ถ้าเช็คทุกที่ Django จะนับเป็น perms_needed
        # ตอนลบเอกสารต้นทาง (SO/PO/เงินกู้ ที่ลบแถวนี้ตาม CASCADE) แล้วตอบ 403
        # แถวฝั่งปลายทางของการโอน (TRANSFER) ลบได้ — ระบบลบแถวต้นให้ด้วย
        # แถวค่าธรรมเนียม (CHARGE) ลบได้ — ล้างยอดที่แถวแม่ให้ (และลบตามตอนลบแถวแม่ที่บันทึกเอง)
        url_name = getattr(getattr(request, 'resolver_match', None), 'url_name', '') or ''
        if obj and obj.source_type not in ('MANUAL', 'TRANSFER', 'CHARGE') and url_name.startswith('stocks_banktransaction_'):
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        if obj.source_obj and not obj.is_account_locked and 'bank_account' in form.changed_data:
            type(obj.source_obj).objects.filter(pk=obj.source_obj.pk).update(bank_account=obj.bank_account)
        if obj.source_type == 'MANUAL' and 'transfer_account' in form.cleaned_data:
            other = form.cleaned_data['transfer_account']
            if other:
                BankTransaction.objects.update_or_create(transfer_peer=obj, defaults={
                    'bank_account': other, 'txn_date': obj.txn_date, 'amount': -obj.amount,
                    'source_type': 'TRANSFER', 'category': obj.category, 'reference': obj.reference,
                    'party': obj.party, 'created_by': obj.created_by,
                    'description': f"{'รับโอนจาก' if obj.amount < 0 else 'โอนไป'} {obj.bank_account.name}"
                                   f"{': ' + obj.description if obj.description else ''}"[:255],
                })
            else:
                BankTransaction.objects.filter(transfer_peer=obj).delete()

    def changelist_view(self, request, extra_context=None):
        if request.method == 'POST' and request.POST.get('action') == 'delete_selected':
            ids = request.POST.getlist(helpers.ACTION_CHECKBOX_NAME)
            if (BankTransaction.objects.filter(pk__in=ids)
                    .exclude(source_type__in=('MANUAL', 'TRANSFER', 'CHARGE')).exists()):
                self.message_user(request, "ลบได้เฉพาะรายการที่บันทึกเอง — รายการจากเอกสาร (A3/A4/A5/A6/M3/แฟคตอริ่ง) "
                                           "ให้แก้/ลบที่เอกสารต้นทาง", messages.ERROR)
                return HttpResponseRedirect(request.get_full_path())
        response = super().changelist_view(request, extra_context)
        cl = getattr(response, 'context_data', {}).get('cl')
        if cl is not None:
            totals = cl.queryset.order_by().aggregate(
                money_in=Sum('amount', filter=Q(amount__gt=0)),
                money_out=Sum('amount', filter=Q(amount__lt=0)))
            money_in = totals['money_in'] or Decimal(0)
            money_out = -(totals['money_out'] or Decimal(0))
            response.context_data['bank_summary'] = {
                'money_in': money_in, 'money_out': money_out, 'net': money_in - money_out,
                'unassigned': BankTransaction.objects.filter(unassigned_txn_q()).count(),
            }
            # บัญชีแฟคตอริ่ง: แถบค้างรับรายเดือน (ส่วนที่เหลือ + IV ที่ยังไม่ขาย) + DC/Rebate ที่ยังไม่ยืนยัน
            selected = BankTxnAccountFilter.selected_value(request.GET.get(BankTxnAccountFilter.parameter_name))
            account = BankAccount.objects.filter(pk=selected).first() if selected.isdigit() else None
            if account is not None and account.account_type == 'FACTORING':
                summary = factoring_receivable_summary(account)
                summary['months'] = [{'label': thai_month_label(m), 'remainder': r, 'unsold': u, 'total': t}
                                     for m, r, u, t in summary['months']]
                response.context_data['factoring_receivable'] = summary
        return response

    @admin.action(description="↩️ ยกเลิกรายการขายแฟคตอริ่ง")
    def cancel_factoring_sale(self, request, queryset):
        """แถวแฟคตอริ่งที่เลือก (เบิก/ส่วนที่เหลือ/รับโอนรายวัน/ค่าธรรมเนียม/ดอกเบี้ย) -> ยกเลิกการขายทั้งรายการที่อยู่เบื้องหลัง
        หน้ายืนยันแสดงทุกการขายที่จะยกเลิกก่อน (รับโอนรายวัน 1 แถว อาจรวมหลายใบ)"""
        keys, rejected = factoring_sales_of_txns(
            queryset.select_related('charge_parent', 'factoring_payment', 'bank_account'))
        if rejected:
            # เลือกแถวอื่นปนมา (เช่น ส่วนที่เหลือที่แฟคตอริ่งจ่ายคืนตอนครบกำหนด) -> ไม่ทำอะไรเลย ให้เลือกใหม่
            lines = format_html_join('', '<li>{} {} {}: {} — <b>{}</b></li>', (
                (f"{t.txn_date:%d/%m/%Y}", t.bank_account.name if t.bank_account_id else '', f"{t.amount:,.2f}",
                 t.description, why) for t, why in rejected[:20]))
            more = f"<li>… และอีก {len(rejected) - 20} รายการ</li>" if len(rejected) > 20 else ''
            self.message_user(request, format_html(
                "⚠️ ยังไม่ได้ยกเลิกอะไร — action นี้ยกเลิกได้เฉพาะรายการขายแฟคตอริ่ง (รับซื้อหนี้: โอนเข้า…เบิกล่วงหน้า, "
                "ค่าธรรมเนียม, ดอกเบี้ย/รับโอนวันเงินเบิกเข้า) แต่เลือกรายการอื่นมาด้วย {} รายการ:<ul>{}{}</ul>"
                "เอาออกแล้วเลือกใหม่", len(rejected), lines, mark_safe(more)), messages.ERROR)
            return None
        if 'apply' in request.POST:
            count = cancel_factoring_sales(keys)
            self.message_user(request, f"ยกเลิกการขายแฟคตอริ่ง {count} รายการแล้ว — ลบเงินเบิก ส่วนที่เหลือ "
                                       f"ค่าธรรมเนียม ดอกเบี้ย และยอดรับโอนที่เกี่ยวข้อง", messages.SUCCESS)
            return None
        today = timezone.localdate()
        sales = {}
        for p in (factoring_sale_rows(keys).select_related('order__customer', 'receipt', 'bank_account')
                  .order_by('order__so_number', 'receipt__receipt_number', 'id')):
            s = sales.setdefault((p.order_id, p.receipt_id), {
                'so': p.order.so_number, 'iv': p.receipt.receipt_number if p.receipt_id else '',
                'customer': p.order.customer.company_name if p.order.customer_id else '',
                'account': p.bank_account.name if p.bank_account_id else '',
                'advance': None, 'remainder': None, 'fee': Decimal(0), 'interest': Decimal(0)})
            s['advance' if p.factoring_role == 'ADVANCE' else 'remainder'] = p
            s['fee'] += p.factoring_fee or 0
            s['interest'] += p.factoring_interest or 0
        rows = list(sales.values())
        for s in rows:
            r = s['remainder']
            s['settled'] = r is not None and _as_date(r.payment_date) <= today
        return TemplateResponse(request, 'admin/stocks/banktransaction/cancel_factoring.html', {
            **self.admin_site.each_context(request),
            'title': "ยกเลิกรายการขายแฟคตอริ่ง", 'opts': self.model._meta, 'rows': rows,
            'any_settled': any(s['settled'] for s in rows),
            'selected_ids': list(queryset.values_list('pk', flat=True)),
            'action_name': 'cancel_factoring_sale', 'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })

    @admin.action(description="🏦 ระบุ/ย้ายสมุดบัญชี")
    def assign_bank_account(self, request, queryset):
        if 'apply' in request.POST:
            form = AssignBankAccountForm(request.POST)
            if form.is_valid():
                account = form.cleaned_data['bank_account']
                loan_rows = queryset.filter(Q(loan_drawdown__isnull=False) | Q(loan_installment__isnull=False)
                                            | Q(factoring_payment__isnull=False) | Q(transfer_peer__isnull=False)
                                            | Q(source_type='FACTORING') | Q(charge_parent__isnull=False))
                skipped = loan_rows.count()
                queryset = queryset.exclude(pk__in=list(loan_rows.values_list('pk', flat=True)))
                rows = list(queryset)
                for model, field in ((SalesPayment, 'sales_payment_id'), (PurchasePaymentLog, 'purchase_payment_id'),
                                     (RebatePayoutPayment, 'rebate_installment_id')):
                    ids = [getattr(t, field) for t in rows if getattr(t, field)]
                    model.objects.filter(pk__in=ids).update(bank_account=account)
                refs = {t.batch_ref for t in rows if t.batch_ref}
                if refs:
                    SalesPayment.objects.filter(batch_ref__in=refs).update(bank_account=account)
                    PurchasePaymentLog.objects.filter(batch_ref__in=refs).update(bank_account=account)
                    RebatePayoutPayment.objects.filter(batch_ref__in=refs, method='SEPARATE').update(bank_account=account)
                count = queryset.update(bank_account=account)
                for ref in refs:
                    rebuild_payment_batch(ref)
                resync_txn_charges(t.pk for t in rows)  # แถวค่าธรรมเนียมย้ายตามแถวแม่
                self.message_user(request, f"ย้าย {count} รายการไปที่ {account} แล้ว", messages.SUCCESS)
                if skipped:
                    self.message_user(request, f"ข้าม {skipped} รายการเงินกู้/แฟคตอริ่ง/ค่าธรรมเนียม "
                                               f"(ระบบกำหนดสมุดบัญชีเอง)", messages.WARNING)
                return None
        else:
            form = AssignBankAccountForm()
        return TemplateResponse(request, 'admin/stocks/banktransaction/assign_account.html', {
            **self.admin_site.each_context(request),
            'title': "ระบุ/ย้ายสมุดบัญชี",
            'opts': self.model._meta,
            'queryset': queryset,
            'form': form,
            'action_checkbox_name': helpers.ACTION_CHECKBOX_NAME,
        })

    @admin.display(description="ที่มา")
    def get_source_link(self, obj):
        if obj.charge_parent_id:
            parent = obj.charge_parent
            url = reverse('admin:stocks_banktransaction_detail' if parent.has_detail
                          else 'admin:stocks_banktransaction_change', args=[parent.pk])
            return format_html('<a href="{}" target="_blank">{} ↗</a>', url, parent.reference or 'รายการหลัก')
        if obj.sales_payment_id:
            url = reverse('admin:stocks_incomereport_change', args=[obj.sales_payment.order_id])
        elif obj.purchase_payment_id:
            url = reverse('admin:stocks_financereport_change', args=[obj.purchase_payment.purchase_order_id])
        elif obj.rebate_payout_id:
            url = reverse('admin:stocks_rebatepayout_change', args=[obj.rebate_payout_id])
        elif obj.rebate_installment_id:
            url = reverse('admin:stocks_rebatepayout_change', args=[obj.rebate_installment.payout_id])
        elif obj.loan_drawdown_id:
            url = reverse('admin:stocks_loan_change', args=[obj.loan_drawdown.loan_id])
        elif obj.loan_installment_id:
            url = reverse('admin:stocks_loan_change', args=[obj.loan_installment.loan_id])
        elif obj.factoring_payment_id:
            url = reverse('admin:stocks_incomereport_change', args=[obj.factoring_payment.order_id])
        elif obj.transfer_peer_id:
            url = reverse('admin:stocks_banktransaction_change', args=[obj.transfer_peer_id])
            return format_html('<a href="{}">รายการต้นทาง ↗</a>', url)
        elif obj.factoring_charge and SalesPayment.objects.filter(
                bank_account_id=obj.bank_account_id, factoring_role='ADVANCE', payment_date=obj.txn_date).exists():
            url = reverse('admin:stocks_bankaccount_factoring_doc',
                          args=[obj.bank_account_id, obj.txn_date.isoformat()])
        elif obj.factoring_charge and SalesPayment.objects.filter(
                bank_account_id=obj.bank_account_id, factoring_role='REMAINDER', payment_date=obj.txn_date).exists():
            url = reverse('admin:stocks_bankaccount_factoring_settle',
                          args=[obj.bank_account_id, obj.txn_date.isoformat()])
        else:
            return '-'
        return format_html('<a href="{}" target="_blank">{} ↗</a>', url, obj.reference or 'เปิดเอกสาร')

    @admin.display(description="วันที่", ordering='txn_date')
    def get_date(self, obj):
        return obj.txn_date.strftime('%d/%m/%Y')

    @staticmethod
    def _clamp3(text, width):
        # แสดงไม่เกิน 3 บรรทัด เกินตัดเป็น ... (เช่น จ่ายเงินรวมหลาย PO) — ดูเต็มในใบ / Export Excel ได้ข้อความเต็ม
        return format_html('<span style="display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;'
                           'overflow:hidden;max-width:{}px;">{}</span>', width, text or '')

    @admin.display(description="บริษัท/บุคคล", ordering='party')
    def get_party(self, obj):
        return self._clamp3(obj.party, 200)

    @admin.display(description="รายละเอียด", ordering='description')
    def get_description(self, obj):
        return self._clamp3(obj.description, 320)

    @admin.display(description="เอกสาร", ordering='reference')
    def get_reference(self, obj):
        return self.get_source_link(obj) if obj.source_type != 'MANUAL' else (obj.reference or '-')

    def _detail_link(self, obj, html):
        # รับ/จ่ายจาก SO-PO-แฟคตอริ่ง (เดี่ยว/รวม): กดยอดเงิน -> แท็บใหม่ ดูว่ามาจาก SO/PO/IV ไหน + กรอกค่าธรรมเนียม
        # แถวค่าธรรมเนียม -> หน้ารายละเอียดของแถวแม่
        target = obj.charge_parent if obj.charge_parent_id else obj
        if not target.has_detail:
            return html
        mark = ' 🧾' if (target.charge_fee or target.charge_other) and not obj.charge_parent_id else ''
        url = reverse('admin:stocks_banktransaction_detail', args=[target.pk])
        return format_html('<a href="{}" target="_blank" title="ดูรายการในยอดนี้ / ค่าธรรมเนียม" '
                           'style="text-decoration:underline dotted;">{}</a>{}', url, html, mark)

    @admin.display(description="เงินเข้า")
    def get_in(self, obj):
        return self._detail_link(obj, _money_html(obj.amount, '#16a34a')) if obj.amount > 0 else ''

    @admin.display(description="เงินออก")
    def get_out(self, obj):
        return self._detail_link(obj, _money_html(-obj.amount, '#dc2626')) if obj.amount < 0 else ''

    def get_urls(self):
        return [path('batch/<str:ref>/', self.admin_site.admin_view(self.batch_view),
                     name='stocks_banktransaction_batch'),
                path('<int:pk>/detail/', self.admin_site.admin_view(self.detail_view),
                     name='stocks_banktransaction_detail'),
                path('party-suggest/', self.admin_site.admin_view(self.party_suggest_view),
                     name='stocks_banktransaction_party_suggest')] + super().get_urls()

    def batch_view(self, request, ref):
        # ลิงก์แบบเดิม (รายการรวม) -> หน้ารายละเอียดของแถวนั้น
        from django.http import Http404
        rows = BankTransaction.objects.filter(batch_ref=ref)
        account = request.GET.get('account', '')
        if account.isdigit():
            rows = rows.filter(bank_account_id=int(account))
        try:
            rows = rows.filter(txn_date=datetime.date.fromisoformat(request.GET['date']))
        except (KeyError, ValueError):
            pass
        txn = rows.order_by('id').first()
        if txn is None:
            raise Http404("ไม่พบรายการ (อาจถูกลบไปแล้ว)")
        return HttpResponseRedirect(reverse('admin:stocks_banktransaction_detail', args=[txn.pk]))

    @staticmethod
    def _detail_rows(txn):
        """เอกสารที่รวมอยู่ในยอดของรายการ — ยอดบาทตามสมุด (จ่าย PO ต่างประเทศ = ยอด × เรทตอนจ่าย)"""
        def sales_row(p, amount, note):
            if p.receipt_id:
                receipts = p.receipt.receipt_number
            else:
                receipts = ', '.join(p.order.receipts.filter(is_cancelled=False).order_by('shipped_date')
                                     .values_list('receipt_number', flat=True))
            return {'doc': p.order.so_number, 'url': reverse('admin:stocks_incomereport_change', args=[p.order_id]),
                    'party': p.order.customer.company_name if p.order.customer_id else '', 'receipts': receipts,
                    'account': p.bank_account, 'date': p.payment_date, 'note': note, 'amount': amount}

        def purchase_row(p):
            po = p.purchase_order
            note = p.notes or ''
            if po.currency != 'THB':
                note = f"{p.amount:,.2f} {po.currency} × {p.exchange_rate:,.4f}" + (f" — {note}" if note else '')
            return {'doc': po.po_number, 'url': reverse('admin:stocks_financereport_change', args=[po.pk]),
                    'party': po.supplier.company_name if po.supplier_id else '', 'receipts': '',
                    'account': p.bank_account, 'date': p.payment_date, 'note': note, 'amount': p.amount_thb}

        sales_related = ('order__customer', 'receipt', 'bank_account')
        if txn.is_factoring_transfer:
            # รับโอนจากแฟคตอริ่งวันนั้น = ยอดสุทธิของทุกใบ (เบิกล่วงหน้า/ส่วนที่เหลือ/รับเงินปกติ) + ภาษีหัก ณ ที่จ่ายคืน
            # ส่วนที่เหลือแสดงยอดเต็มของใบ แล้วแยกบรรทัดหักดอกเบี้ย / หัก DC-Rebate-ลดหนี้ ให้เห็นว่ายอดโอนสุทธิมาจากไหน
            # (ใบที่ถูกหักจนหมดก็ยังแสดง — เดิมแสดงยอดหลังหักและซ่อนใบที่เหลือ 0 ทำให้ไม่เห็นยอด Rebate ที่หัก)
            labels = {'ADVANCE': "เบิกล่วงหน้า", 'REMAINDER': "ส่วนที่เหลือ", '': "รับเงิน (ไม่ได้ขายแฟคตอริ่ง)"}
            rows, interest, deducted = [], Decimal(0), {}
            for p in (SalesPayment.objects.filter(
                    bank_account__account_type='FACTORING', bank_account__linked_account_id=txn.bank_account_id,
                    payment_date=txn.txn_date).filter(~Q(factoring_net=0) | Q(factoring_role='REMAINDER'))
                    .select_related(*sales_related).order_by('bank_account__name', 'id')):
                if p.factoring_role != 'REMAINDER':
                    rows.append(sales_row(p, round_money(p.factoring_net), labels.get(p.factoring_role, '')))
                    continue
                gross = round_money(p.amount)
                rows.append(sales_row(p, gross, labels['REMAINDER']))
                diff = gross - round_money(p.factoring_net)
                part = min(round_money(p.factoring_interest or 0), diff)
                interest += part
                month = (p.factoring_customer_paid_date or _as_date(p.payment_date)).replace(day=1)
                key = (p.order.customer_id, month)
                deducted[key] = deducted.get(key, Decimal(0)) + diff - part
            rows.sort(key=lambda r: (str(r['account']), r['receipts'] or r['doc']))
            if interest:
                rows.append({'doc': '', 'url': '', 'party': '', 'receipts': '', 'account': '', 'date': txn.txn_date,
                             'note': "หักดอกเบี้ยแฟคตอริ่ง (ส่วนที่เหลือ)", 'amount': -interest})
            for (customer_id, month), amount in sorted(deducted.items(), key=lambda kv: (kv[0][1], kv[0][0] or 0)):
                if not amount:
                    continue
                # รายการ A6 ที่ชำระตามกำหนดรอบนี้ — 1 บรรทัดต่อรายการ ต่อท้าย DC/Rebate (เห็นว่ามาจากสัญญาไหน)
                contract_rows = []
                in_month = {'factoring_payment__order__customer_id': customer_id, 'txn_date__gte': month,
                            'txn_date__lt': add_months(month, 1, 1)}
                for t in (BankTransaction.objects.filter(rebate_installment__isnull=False, **in_month)
                          .select_related('bank_account', 'rebate_installment__payout').order_by('id')):
                    used = min(round_money(-t.amount), amount)
                    if used <= 0:
                        continue
                    amount -= used
                    contract_rows.append({'doc': t.reference or 'A6',
                                 'url': reverse('admin:stocks_rebatepayout_change',
                                                args=[t.rebate_installment.payout_id]),
                                 'party': t.party, 'receipts': '', 'account': t.bank_account, 'date': t.txn_date,
                                 'note': t.description, 'amount': -used})
                if not amount:
                    rows.extend(contract_rows)
                    continue
                lump = (BankTransaction.objects.filter(
                    source_type='FACTORING', reference='หัก DC/Rebate/ลดหนี้',
                    factoring_payment__order__customer_id=customer_id, txn_date__gte=month,
                    txn_date__lt=add_months(month, 1, 1)).select_related('bank_account').first())
                note = f"หัก DC/Rebate/ลดหนี้ รอบ {month:%m/%Y}"
                if lump is not None:
                    note += f" — ทั้งรอบ: {lump.description}" + (
                        "" if round_money(-lump.amount) == amount else f" (หักในยอดโอนวันนี้ {amount:,.2f})")
                rows.append({'doc': 'หัก DC/Rebate/ลดหนี้', 'party': lump.party if lump else '',
                             'url': (reverse('admin:stocks_banktransaction_changelist')
                                     + f"?account={lump.bank_account_id}") if lump else '',
                             'receipts': '', 'account': lump.bank_account if lump else '',
                             'date': lump.txn_date if lump else txn.txn_date, 'note': note, 'amount': -amount})
                rows.extend(contract_rows)
            tax = factoring_wht_by_day().get((txn.bank_account_id, txn.txn_date))
            if tax:
                rows.append({'doc': '', 'url': '', 'party': '', 'receipts': '', 'account': '', 'date': txn.txn_date,
                             'note': "ภาษีหัก ณ ที่จ่ายที่แฟคตอริ่งคืน", 'amount': tax})
            return rows
        if txn.batch_ref:
            # เฉพาะสมุดบัญชี/วันที่ของแถวนี้ (ชุดเดียวกันอาจแยกหลายบัญชี เช่น ลูกค้าตั้งบัญชีรับโอนต่างกัน)
            cond = {'batch_ref': txn.batch_ref, 'bank_account_id': txn.bank_account_id, 'payment_date': txn.txn_date}
            contract_cond = {'batch_ref': txn.batch_ref, 'bank_account_id': txn.bank_account_id,
                             'paid_date': txn.txn_date, 'method': 'SEPARATE'}
            contract_rows = [{
                'doc': i.payout.display_name, 'url': reverse('admin:stocks_rebatepayout_change', args=[i.payout_id]),
                'party': i.payout.party_name, 'receipts': '', 'account': i.bank_account, 'date': i.paid_date,
                'note': ' '.join(x for x in (i.payout.category.name if i.payout.category_id else '',
                                             i.payout.period_label, i.ref) if x),
                'amount': -i.amount_thb,
            } for i in RebatePayoutPayment.objects.filter(**contract_cond).select_related(
                'payout__contract__customer', 'payout__purchase_contract__supplier', 'payout__customer',
                'payout__category', 'bank_account').order_by('id')]
            return ([sales_row(p, p.amount, p.remark) for p in SalesPayment.objects.filter(**cond)
                     .select_related(*sales_related).order_by('id')]
                    + [purchase_row(p) for p in PurchasePaymentLog.objects.filter(**cond)
                       .select_related('purchase_order__supplier', 'bank_account').order_by('id')]
                    + contract_rows)
        if txn.sales_payment_id:
            p = SalesPayment.objects.select_related(*sales_related).get(pk=txn.sales_payment_id)
            return [sales_row(p, p.amount, p.remark)]
        if txn.purchase_payment_id:
            return [purchase_row(PurchasePaymentLog.objects.select_related('purchase_order__supplier', 'bank_account')
                                 .get(pk=txn.purchase_payment_id))]
        if txn.source_type == 'MANUAL':
            return [{'doc': txn.reference or 'แก้ไขรายการ',
                     'url': reverse('admin:stocks_banktransaction_change', args=[txn.pk]), 'receipts': '',
                     'party': txn.party, 'account': txn.bank_account, 'date': txn.txn_date,
                     'note': ' · '.join(x for x in (txn.category.name if txn.category_id else '', txn.description) if x),
                     'amount': abs(txn.amount)}]
        return []

    @staticmethod
    def _read_charges(post):
        """ช่องค่าธรรมเนียม/ค่าอื่นๆ/สกุลเงิน/เรท -> (ค่าที่จะบันทึก, ข้อความผิดพลาด)"""
        def money(name, label):
            text = (post.get(name) or '').replace(',', '').strip()
            try:
                value = Decimal(text) if text else Decimal(0)
                if not value.is_finite() or value < 0 or value >= Decimal('1e14'):
                    raise ValueError
            except (ValueError, ArithmeticError):
                errors.append(f"{label}: กรอกตัวเลข 0 ขึ้นไป")
                return Decimal(0)
            if value != value.quantize(Decimal('0.01')):
                errors.append(f"{label}: ทศนิยมได้ 2 ตำแหน่ง")
            return value

        errors = []
        values = {'charge_fee': money('charge_fee', "ค่าธรรมเนียม"),
                  'charge_other': money('charge_other', "ค่าอื่นๆ"),
                  'charge_other_label': (post.get('charge_other_label') or '').strip()[:100]}
        currency = post.get('charge_currency') or 'THB'
        if currency not in CURRENCY_LABELS:
            errors.append("สกุลเงินไม่ถูกต้อง")
            currency = 'THB'
        rate = Decimal(1)
        if currency != 'THB':
            text = (post.get('charge_rate') or '').replace(',', '').strip()
            try:
                rate = Decimal(text)
                if not rate.is_finite() or rate <= 0 or rate >= Decimal('1e8') or rate != rate.quantize(Decimal('0.0001')):
                    raise ValueError
            except (ValueError, ArithmeticError):
                errors.append(f"เรทแลกเปลี่ยน: กรอกบาทต่อ 1 {currency} มากกว่า 0 (ทศนิยมได้ 4 ตำแหน่ง)")
                rate = Decimal(1)
        if values['charge_other'] and not values['charge_other_label']:
            errors.append("ค่าอื่นๆ: ระบุว่าเป็นค่าอะไร")
        values.update(charge_currency=currency, charge_rate=rate)
        return values, errors

    def detail_view(self, request, pk):
        from django.http import Http404
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        txn = BankTransaction.objects.select_related('bank_account', 'category').filter(pk=pk).first()
        if txn is None or not txn.has_detail:
            raise Http404("ไม่พบรายการ (อาจถูกลบไปแล้ว)")
        can_edit = self.has_change_permission(request, txn)
        form_values, errors = None, []
        if request.method == 'POST' and can_edit:
            form_values, errors = self._read_charges(request.POST)
            if not errors:
                for field, value in form_values.items():
                    setattr(txn, field, value)
                txn.save(update_fields=list(form_values))  # post_save -> แถวค่าธรรมเนียมในสมุด (sync_txn_charges)
                self.message_user(request, "บันทึกค่าธรรมเนียมแล้ว", messages.SUCCESS)
                return HttpResponseRedirect(request.path)
            for e in errors:
                self.message_user(request, e, messages.ERROR)
        income = txn.amount > 0
        kind = 'รับเงิน' if income else 'จ่ายเงิน'
        rows = self._detail_rows(txn)
        total = sum((r['amount'] for r in rows), Decimal(0))
        charges = [{'label': label, 'amount': amount, 'thb': thb} for _k, label, amount, thb in txn.charge_lines()]
        charge_total = sum((c['thb'] for c in charges), Decimal(0))
        if form_values is None:
            form_values = {'charge_fee': txn.charge_fee, 'charge_other': txn.charge_other,
                           'charge_other_label': txn.charge_other_label, 'charge_currency': txn.charge_currency,
                           'charge_rate': txn.charge_rate}
        if txn.batch_ref:
            source = f'ยอด{kind}ก้อนนี้มาจากการกดชำระหลายใบ/หลายรายการพร้อมกัน — ในสมุดบัญชีลงเป็นรายการเดียว'
        elif txn.is_factoring_transfer:
            source = "ยอดรับโอนจากแฟคตอริ่งวันนี้ (รวมทุกใบในวันเดียวกัน) — ในสมุดบัญชีลงเป็นรายการเดียว"
        elif txn.source_type == 'MANUAL':
            source = f"{kind}ที่บันทึกเอง — แก้ยอด/วันที่ได้ที่ลิงก์ในตาราง"
        else:
            source = f"{kind}จากเอกสารนี้ — แก้ยอด/วันที่ที่เอกสารต้นทาง"
        return TemplateResponse(request, 'admin/stocks/banktransaction/txn_detail.html', {
            **self.admin_site.each_context(request),
            'title': f"รายการใน{kind}" + ("ยอดรวม" if len(rows) > 1 else ""), 'opts': self.model._meta,
            'txn': txn, 'rows': rows, 'kind': kind, 'income': income, 'source': source, 'total': total,
            'charges': charges, 'net': total - charge_total if income else total + charge_total,
            'can_edit': can_edit, 'values': form_values, 'currencies': CURRENCY_CHOICES,
        })

    @admin.display(description="คงเหลือ")
    def get_balance(self, obj):
        if not obj.bank_account_id or obj.txn_date < obj.bank_account.opening_date:
            return '—'
        return format_html('<b>{}</b>', _money_html(obj.running_balance,
                                                    '#dc2626' if obj.running_balance < 0 else None))


@admin.register(BankTransactionCategory)
class BankTransactionCategoryAdmin(UnfoldModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)


class LoanDrawdownFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        rows = [f.cleaned_data for f in self.forms
                if f.cleaned_data and not f.cleaned_data.get('DELETE') and f.cleaned_data.get('amount')]
        if not rows:
            raise ValidationError("ต้องมีรายการรับเงินต้นอย่างน้อย 1 ครั้ง")
        first = min(r['draw_date'] for r in rows if r.get('draw_date'))
        due = self.instance.first_due_date
        if due and first and due < first:
            raise ValidationError(f"วันครบกำหนดงวดแรก ({due:%d/%m/%Y}) ต้องไม่ก่อนวันที่รับเงินต้นครั้งแรก "
                                  f"({first:%d/%m/%Y})")


class PlaceholderInlineMixin:
    """ตาราง inline บนมือถือมองไม่เห็นหัวคอลัมน์ -> ใส่คำอธิบายในช่อง (placeholder) ว่าช่องนี้กรอกอะไร
    widths: ช่องที่กรอกสั้นๆ (เช่น เลขงวด) ย่อให้พอดี placeholder / comma_preview: แสดงตัวเลขมีคอมมาขวาของช่อง
    (js/amount_comma_preview.js — แค่แสดง ไม่ส่งไปบันทึก)"""
    placeholders = {}
    widths = {}
    comma_preview = ()

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if field is None:
            return field
        attrs = field.widget.attrs
        if db_field.name in self.placeholders:
            attrs['placeholder'] = self.placeholders[db_field.name]
        if db_field.name in self.widths:
            attrs['style'] = f"min-width:0;width:{self.widths[db_field.name]};"
        if db_field.name in self.comma_preview:
            attrs['data-comma-preview'] = '1'
        return field


class LoanDrawdownInline(PlaceholderInlineMixin, UnfoldTabularInline):
    model = LoanDrawdown
    formset = LoanDrawdownFormSet
    extra = 1
    fields = ('draw_date', 'amount', 'notes')
    placeholders = {'draw_date': "วันที่รับเงินต้น", 'amount': "ยอดเงินต้นที่รับ (บาท)",
                    'notes': "หมายเหตุ (ถ้ามี)"}
    comma_preview = ('amount',)


class RateDecimalField(forms.DecimalField):
    """อัตราดอกเบี้ยทศนิยมไม่เกิน 3 ตำแหน่ง — ศูนย์ท้าย (5.0000 จากหน้าที่เปิดค้างไว้ก่อนแก้) ไม่นับ"""

    def validate(self, value):
        super().validate(value)
        if value is not None and value != value.quantize(Decimal('0.001')):
            raise ValidationError("อัตราดอกเบี้ยทศนิยมได้ไม่เกิน 3 ตำแหน่ง")


class LoanRateForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.annual_rate is not None:
            self.initial['annual_rate'] = self.instance.annual_rate.quantize(Decimal('0.001'))  # แสดง 3 ตำแหน่ง


class LoanRateInline(PlaceholderInlineMixin, UnfoldTabularInline):
    model = LoanRate
    form = LoanRateForm
    extra = 1
    fields = ('from_period', 'from_date', 'annual_rate')
    placeholders = {'from_period': "งวดที่ เช่น 1", 'from_date': "หรือ เริ่มวันที่",
                    'annual_rate': "% ต่อปี เช่น 5.250"}
    widths = {'from_period': '7.5rem', 'annual_rate': '10rem'}

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == 'annual_rate':
            # อัตราดอกเบี้ยกรอกได้ 3 ตำแหน่ง (เก็บใน DB 4 ตำแหน่ง)
            field.widget.attrs['step'] = '0.001'
            field = RateDecimalField(min_value=0, max_value=Decimal('9999.999'), label=field.label,
                                     required=field.required, widget=field.widget, help_text=field.help_text)
        return field


class LoanInstallmentInline(UnfoldTabularInline):
    model = LoanInstallment
    extra = 0
    fields = ('period_no', 'due_date', 'annual_rate', 'principal_amount', 'interest_amount', 'get_total',
              'get_balance_after', 'get_status')
    readonly_fields = ('get_total', 'get_balance_after', 'get_status')
    verbose_name_plural = "ตารางผ่อนชำระ (งวดที่ถึงกำหนดจะลงรายการเดินบัญชีเอง)"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('bank_txn')

    @admin.display(description="ยอดชำระ")
    def get_total(self, obj):
        return f"{obj.total_amount:,.2f}" if obj.pk else '-'

    @admin.display(description="เงินต้นคงเหลือ")
    def get_balance_after(self, obj):
        return f"{obj.balance_after:,.2f}" if obj.pk else '-'

    @admin.display(description="สถานะ")
    def get_status(self, obj):
        if not obj.pk:
            return '-'
        if obj.is_posted:
            url = reverse('admin:stocks_banktransaction_change', args=[obj.bank_txn.pk])
            return format_html('<a href="{}" style="color:#16a34a">✔ ตัดบัญชีแล้ว</a>', url)
        return '⏳ รอครบกำหนด'


class LoanAdminForm(forms.ModelForm):
    regenerate_schedule = forms.BooleanField(
        label="สร้างตารางผ่อนใหม่", required=False,
        help_text="ลบงวดที่ยังไม่ตัดบัญชี แล้วคำนวณใหม่ตามเงื่อนไข/อัตราดอกเบี้ยปัจจุบัน (งวดที่ตัดบัญชีแล้วเก็บไว้)")

    class Meta:
        model = Loan
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get('installment_amount')
        if field is not None:
            # ช่องสั้นลง + ตัวเลขมีคอมมาทางขวาของช่อง (js/amount_comma_preview.js — แค่แสดง)
            field.widget.attrs.update({'data-comma-preview': '1', 'style': 'min-width:0;width:12rem;'})
            if self.instance.installment_amount is not None:
                self.initial['installment_amount'] = round_money(self.instance.installment_amount)  # แสดง 2 ตำแหน่ง


@admin.register(Loan)
class LoanAdmin(UnfoldModelAdmin):
    form = LoanAdminForm

    class Media:
        js = ('js/amount_comma_preview.js',)
    list_display = ('name', 'lender', 'bank_account', 'get_principal', 'loan_date', 'term_months',
                    'get_outstanding', 'get_next_due', 'is_active')
    list_filter = ('is_active', 'bank_account')
    search_fields = ('name', 'lender')
    autocomplete_fields = ['bank_account']
    inlines = [LoanDrawdownInline, LoanRateInline, LoanInstallmentInline]
    readonly_fields = ('get_principal', 'loan_date')
    fieldsets = (
        (None, {'fields': ('name', 'lender', 'bank_account', 'get_principal', 'loan_date', 'record_disbursement')}),
        ("เงื่อนไขการผ่อน", {'fields': ('first_due_date', 'term_months', 'repayment_method', 'installment_amount',
                                       'interest_method', 'regenerate_schedule')}),
        (None, {'fields': ('is_active', 'notes')}),
    )

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        loan = form.instance
        loan.refresh_principal()
        has_pending = loan.installments.filter(bank_txn__isnull=True).exists()
        drawdowns_changed = any(fs.model is LoanDrawdown and fs.has_changed() for fs in formsets)
        # สร้างเองเมื่อ: ยังไม่มีงวดค้าง (เพิ่งกรอกเงื่อนไขครบ/ลบงวดทิ้งหมด), เพิ่ม/แก้การรับเงินต้น, หรือติ๊กสร้างใหม่
        if (form.cleaned_data.get('regenerate_schedule') or (change and drawdowns_changed)
                or (not has_pending and loan.outstanding_principal > 0)):
            if loan.is_schedule_ready():
                loan.generate_schedule()
                self.message_user(request, "สร้างตารางผ่อนชำระแล้ว (งวดที่ตัดบัญชีแล้วเก็บไว้ตามเดิม)",
                                  messages.SUCCESS)
            else:
                self.message_user(request, "ยังสร้างตารางผ่อนไม่ได้: กรอกรับเงินต้น, วันครบกำหนดงวดแรก, จำนวนงวด "
                                           "และอัตราดอกเบี้ยอย่างน้อย 1 แถว (0 ได้)", messages.WARNING)
        else:
            loan.recalc_balances()
        run_due_loan_installments()  # งวดที่เลยกำหนดแล้ว (เช่น กรอกเงินกู้ย้อนหลัง) ลงสมุดทันที

    @admin.display(description="เงินต้นรวม", ordering='principal')
    def get_principal(self, obj):
        return f"{obj.principal:,.2f}"

    @admin.display(description="เงินต้นคงเหลือ")
    def get_outstanding(self, obj):
        return format_html('<b>{}</b>', f"{obj.outstanding_principal:,.2f}")

    @admin.display(description="งวดถัดไป")
    def get_next_due(self, obj):
        nxt = obj.installments.filter(bank_txn__isnull=True).order_by('due_date').first()
        if not nxt:
            return '-'
        return f"{nxt.due_date:%d/%m/%Y} ({nxt.total_amount:,.2f})"


# ==========================================
# O3. แผนกผลิต / O4. เครื่องจักร
# ==========================================
from django.forms.models import BaseInlineFormSet


class _SafeAutocompleteSelect(AutocompleteSelect):
    # ค่าที่ส่งมาไม่ใช่เลข id (เช่นแก้ POST เอง) -> ไม่ให้ query พังตอน render ฟอร์มกลับพร้อม error
    def optgroups(self, name, value, attr=None):
        value = [v for v in value if str(v).isdigit()]
        return super().optgroups(name, value, attr)


class DepartmentMachineForm(forms.ModelForm):
    # แถวใน inline O3 = เลือกเครื่องจักรที่มีอยู่แล้วใน O4 (ค้นหาได้) ไม่ใช่สร้างเครื่องใหม่
    # ใช้ FK MachineProductCapacity.machine เป็นต้นทาง URL autocomplete ของ Machine (ไม่มี FK อื่นชี้ Machine)
    machine_pick = forms.ModelChoiceField(
        queryset=Machine.objects.all(), required=False, label="ชื่อเครื่องจักร",
        widget=_SafeAutocompleteSelect(MachineProductCapacity._meta.get_field('machine'), admin.site))

    class Meta:
        model = Machine
        fields = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # แถวเดิม: ล็อกไว้ (จะเปลี่ยนเครื่อง = ลบแถวแล้วเพิ่มแถวใหม่)
            self.fields['machine_pick'].initial = self.instance.pk
            self.fields['machine_pick'].disabled = True

    def clean(self):
        cleaned = super().clean()
        if not self.instance.pk and self.has_changed() and not cleaned.get('machine_pick')                 and not cleaned.get('DELETE'):
            raise ValidationError({'machine_pick': "กรุณาเลือกเครื่องจักร"})
        return cleaned


class DepartmentMachineFormSet(BaseInlineFormSet):
    def save_new(self, form, commit=True):
        # ไม่สร้าง Machine ใหม่ แต่ย้ายเครื่องที่เลือกมาอยู่แผนกนี้
        machine = form.cleaned_data['machine_pick']
        machine.department = self.instance
        if commit:
            machine.save(update_fields=['department'])
        return machine

    def delete_existing(self, obj, commit=True):
        # ลบแถว = เอาเครื่องออกจากแผนก ไม่ลบเครื่องจักรใน O4
        obj.department = None
        if commit:
            obj.save(update_fields=['department'])


class DepartmentMachineInline(UnfoldTabularInline):
    model = Machine
    form = DepartmentMachineForm
    formset = DepartmentMachineFormSet
    fk_name = 'department'
    extra = 1
    fields = ('machine_pick', 'machine_type_display')
    readonly_fields = ('machine_type_display',)
    verbose_name = "เครื่องจักร"
    verbose_name_plural = "เครื่องจักรในแผนก"

    @admin.display(description="ประเภทเครื่องจักร")
    def machine_type_display(self, obj):
        return (obj.machine_type or "-") if obj and obj.pk else "-"


@admin.register(ProductionDepartment)
class ProductionDepartmentAdmin(UnfoldModelAdmin):
    list_display = ('name', 'labor_cost_display', 'machine_list')
    search_fields = ('name', 'machines__name')
    fields = ('name', 'labor_cost_per_hour', 'notes')
    inlines = [DepartmentMachineInline]

    @admin.display(description="ค่าแรงต่อชั่วโมง", ordering='labor_cost_per_hour')
    def labor_cost_display(self, obj):
        return f"{obj.labor_cost_per_hour:,.2f}"

    @admin.display(description="เครื่องจักร")
    def machine_list(self, obj):
        names = [m.name for m in obj.machines.all()]
        return ", ".join(names) if names else "-"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('machines')


class MachineProductCapacityFormSet(BaseInlineFormSet):
    def clean(self):
        # สินค้า/บาร์โค้ดซ้ำในเครื่องเดียวกัน (ในฟอร์มเดียว) -> แจ้ง error แทน IntegrityError
        super().clean()
        seen = set()
        for form in self.forms:
            if not hasattr(form, 'cleaned_data') or not form.cleaned_data or form.cleaned_data.get('DELETE'):
                continue
            product = form.cleaned_data.get('product')
            barcode = form.cleaned_data.get('barcode_obj')
            if not product:
                continue
            key = ('b', barcode.pk) if barcode else ('p', product.pk)
            if key in seen:
                form.add_error('barcode_obj' if barcode else 'product', "รายการนี้ซ้ำกับแถวอื่นในเครื่องเดียวกัน")
            seen.add(key)


class MachineProductCapacityInline(UnfoldTabularInline):
    model = MachineProductCapacity
    formset = MachineProductCapacityFormSet
    extra = 1
    autocomplete_fields = ['product', 'barcode_obj']
    fields = ('product', 'barcode_obj', 'output_qty', 'hours', 'min_lot', 'scrap_per_lot', 'workers')


@admin.register(Machine)
class MachineAdmin(UnfoldModelAdmin):
    list_display = ('name', 'machine_type', 'department', 'daily_hours_display', 'product_count')
    list_filter = ('department', 'machine_type')
    search_fields = ('name', 'machine_type', 'department__name')
    autocomplete_fields = ['department']
    fields = ('name', 'machine_type', 'department', 'daily_hours', 'notes')
    inlines = [MachineProductCapacityInline]
    actions = ['copy_machines']

    class Media:
        js = ('js/text_suggest.js', 'js/machine_type_suggest.js', 'js/machine_capacity_inline.js')

    @staticmethod
    def next_copy_name(name):
        """ชื่อเครื่องที่คัดลอก: "<ชื่อเดิม> #n" n = เลขสูงสุดที่มีอยู่ + 1 (คัดลอกจาก #1 ก็ต่อเลขจากชื่อหลักเหมือนกัน)"""
        import re
        base = re.sub(r'\s*#\d+$', '', name).strip() or name
        pattern = re.compile(r'^' + re.escape(base) + r' #(\d+)$')
        nums = [int(m.group(1)) for m in
                (pattern.match(n) for n in Machine.objects.filter(name__startswith=base).values_list('name', flat=True)) if m]
        max_len = Machine._meta.get_field('name').max_length
        n = max(nums, default=0) + 1
        while True:
            # ชื่อยาวเกินต้องตัดชื่อเดิมให้พอใส่ #n -> กันชื่อชนด้วยการไล่เลขจนกว่าจะไม่ซ้ำ
            suffix = f" #{n}"
            candidate = base[:max_len - len(suffix)] + suffix
            if not Machine.objects.filter(name=candidate).exists():
                return candidate
            n += 1

    @admin.action(description="คัดลอกเครื่องจักร (ชื่อเดิม #เลขถัดไป พร้อมรายการสินค้า)")
    def copy_machines(self, request, queryset):
        created = []
        with transaction.atomic():
            for machine in queryset.order_by('name'):
                new = Machine.objects.create(name=self.next_copy_name(machine.name), machine_type=machine.machine_type,
                                             department=machine.department, daily_hours=machine.daily_hours,
                                             notes=machine.notes)
                MachineProductCapacity.objects.bulk_create([
                    MachineProductCapacity(machine=new, product_id=c.product_id, barcode_obj_id=c.barcode_obj_id,
                                           output_qty=c.output_qty, hours=c.hours, min_lot=c.min_lot,
                                           scrap_per_lot=c.scrap_per_lot, workers=c.workers)
                    for c in machine.capacities.all()])
                created.append(new.name)
        self.message_user(request, "คัดลอกแล้ว: " + ", ".join(created), messages.SUCCESS)

    @admin.display(description="เวลาผลิตต่อวัน", ordering='daily_hours')
    def daily_hours_display(self, obj):
        hours = obj.default_day_hours
        text = f"{hours:,.2f}".rstrip('0').rstrip('.')
        return f"{text} ชม." + ("" if obj.daily_hours is not None else " (ค่าเริ่มต้น)")

    @admin.display(description="จำนวนสินค้า")
    def product_count(self, obj):
        return obj.capacities.count()

    def type_suggest_view(self, request):
        # ช่อง ประเภทเครื่องจักร: ประเภทที่เคยกรอก เรียงใช้บ่อยก่อน (แบบช่อง บริษัท/บุคคล ใน M2)
        from django.http import JsonResponse
        from django.db.models import Count
        if not self.has_view_or_change_permission(request):
            return JsonResponse({'error': 'forbidden'}, status=403)
        rows = (Machine.objects.exclude(machine_type='').values('machine_type')
                .annotate(n=Count('id')).order_by('-n', 'machine_type'))
        names = list(dict.fromkeys(r['machine_type'].strip() for r in rows if r['machine_type'].strip()))[:200]
        return JsonResponse({'names': names})

    def get_urls(self):
        return [path('type-suggest/', self.admin_site.admin_view(self.type_suggest_view),
                     name='stocks_machine_type_suggest')] + super().get_urls()
