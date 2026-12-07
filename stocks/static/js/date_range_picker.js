document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('#changelist-filter input[type="text"]').forEach(function (input) {
        var name = input.name || '';
        if (name.endsWith('__gte') || name.endsWith('__lte') || input.placeholder === 'From' || input.placeholder === 'To') {
            input.type = 'date';
        }
    });

    // ตัวกรองช่วงวันเวลา (Unfold RangeDateTimeFilter: <field>_from_0/_1, <field>_to_0/_1)
    // เลือกวันที่แล้วช่องเวลายังว่าง -> ใส่เวลาให้เอง: เริ่ม 00:00:00, สิ้นสุด 23:59:59 (ทั้งวัน)
    // ช่องเวลาว่าง ตัวกรองฝั่งนั้นจะไม่ทำงานเลย และถ้าใส่ 00:00 ที่วันสิ้นสุด รายการของวันนั้นจะหลุด
    // เวลาที่ผู้ใช้แก้เองไม่ถูกทับ (เติมเฉพาะตอนช่องเวลาว่าง)
    var TIMES = {from: '00:00:00', to: '23:59:59'};

    function fillTimes(scope) {
        (scope || document).querySelectorAll('input[name$="_from_0"], input[name$="_to_0"]').forEach(function (dateInput) {
            if (!dateInput.value.trim() || !dateInput.form) return;
            var side = /_from_0$/.test(dateInput.name) ? 'from' : 'to';
            var timeInput = dateInput.form.querySelector('input[name="' + dateInput.name.replace(/_0$/, '_1') + '"]');
            if (timeInput && !timeInput.value.trim()) timeInput.value = TIMES[side];
        });
    }

    // ปฏิทินของ Unfold ใส่ค่าวันที่โดยไม่ยิง event change -> เช็คหลังคลิกทุกครั้งด้วย
    ['change', 'input', 'focusout'].forEach(function (type) {
        document.addEventListener(type, function (e) {
            if (e.target && /_(from|to)_0$/.test(e.target.name || '')) fillTimes(e.target.form);
        });
    });
    document.addEventListener('click', function () { setTimeout(fillTimes, 0); });
    document.addEventListener('submit', function (e) { fillTimes(e.target); }, true);
});
