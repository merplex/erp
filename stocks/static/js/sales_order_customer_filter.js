(function () {
    'use strict';

    // ใบสั่งขาย: แนบ customer_id ของลูกค้าที่เลือกอยู่ในหน้า (ยังไม่ต้อง save) ไปกับ autocomplete ช่องบาร์โค้ด/สินค้า
    // ของรายการขาย — ลูกค้าติ๊ก "จำหน่ายเฉพาะสินค้าที่มีสัญญาเท่านั้น" ระบบแสดงเฉพาะที่มีราคาสัญญา
    // (sales_contract_filter ใน stocks/admin.py) แบบเดียวกับ purchase_order_supplier_filter.js
    document.addEventListener('DOMContentLoaded', function () {
        var $ = window.django ? django.jQuery : window.jQuery;
        if (!$) return;

        var $customerField = $('#id_customer');
        if (!$customerField.length) return;

        var FIELDS = ['product', 'barcode_obj'];
        function hasField(text) {
            return FIELDS.some(function (f) { return new RegExp('(^|[?&])field_name=' + f + '(&|$)').test(text); });
        }
        $.ajaxPrefilter(function (options) {
            if (!options.url || options.url.indexOf('/admin/autocomplete/') === -1) return;
            var customerId = $customerField.val();
            if (!customerId) return;

            if (options.data && typeof options.data === 'object') {
                if (FIELDS.indexOf(options.data.field_name) === -1) return;
                options.data.customer_id = customerId;
            } else if (typeof options.data === 'string') {
                if (!hasField(options.data)) return;
                options.data += '&customer_id=' + encodeURIComponent(customerId);
            } else if (hasField(options.url.split('?')[1] || '')) {
                options.url += (options.url.indexOf('?') === -1 ? '?' : '&') + 'customer_id=' + encodeURIComponent(customerId);
            }
        });
    });
}());
