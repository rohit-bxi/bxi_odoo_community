from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError
from datetime import date, timedelta
import logging


_logger = logging.getLogger(__name__)


class HrEmployeeLeave(models.Model):
    _inherit = 'hr.leave'

    is_submission_email_sent = fields.Boolean(
        string="Submission Email Sent",
        default=False,
        copy=False
    )
    is_sick_leave_origin = fields.Boolean(
        string="Original Sick Leave Request",
        default=False,
        copy=False,
        index=True,
    )

    def _check_and_send_leave_notification(self):
        for rec in self:
            if rec.is_submission_email_sent:
                continue
            if rec.state not in ('draft', 'cancel', 'refuse'):
                rec._send_leave_submission_email()

    def _send_leave_submission_email(self):
        """
        Send the leave submission notification using the
        'email_template_leave_request_submitted' mail template.

        Sender:
            hrsupport@bxitech.com

        Recipients:
            Employee manager + HR Support
        """
        Mail = self.env["mail.mail"]

        for rec in self:
            if rec.is_submission_email_sent:
                continue

            # -------------------------------------------------
            # FIND EMPLOYEE MANAGER
            # -------------------------------------------------
            manager = (
                rec.employee_id.parent_id
                or rec.employee_id.leave_manager_id
            )

            if not manager:
                _logger.warning(
                    "LEAVE EMAIL NOT SENT: Leave ID %s (%s) has no manager.",
                    rec.id,
                    rec.employee_id.name,
                )
                continue

            manager_email = (
                manager.work_email
                or (
                    manager.user_id
                    and manager.user_id.email
                )
            )

            if not manager_email:
                _logger.warning(
                    "LEAVE EMAIL NOT SENT: Manager %s has no email address "
                    "for leave ID %s.",
                    manager.name,
                    rec.id,
                )
                continue

            # -------------------------------------------------
            # RECIPIENTS
            # -------------------------------------------------
            recipients = [
                manager_email.strip(),
                "hrsupport@bxitech.com",
            ]

            recipients = list(
                dict.fromkeys(
                    email.strip()
                    for email in recipients
                    if email and email.strip()
                )
            )

            email_to = ",".join(recipients)

            # -------------------------------------------------
            # RENDER AND SEND USING THE CONFIGURED MAIL TEMPLATE
            # -------------------------------------------------
            template = self.env.ref(
                "bxi_leave_management.email_template_leave_request_submitted",
                raise_if_not_found=False,
            )

            if not template:
                _logger.warning(
                    "LEAVE EMAIL NOT SENT: Mail template "
                    "'email_template_leave_request_submitted' not found "
                    "for leave ID %s.",
                    rec.id,
                )
                continue

            _logger.info(
                "LEAVE EMAIL: Sending submission email via template. "
                "Leave ID=%s | Employee=%s | Manager=%s | To=%s",
                rec.id,
                rec.employee_id.name,
                manager.name,
                email_to,
            )

            mail_id = template.sudo().send_mail(
                rec.id,
                force_send=True,
                email_values={
                    "email_to": email_to,
                    "email_from": "hrsupport@bxitech.com",
                    "recipient_ids": [],
                },
            )

            mail = Mail.sudo().browse(mail_id)

            # Only mark as sent after send() succeeds.
            rec.sudo().write({
                "is_submission_email_sent": True,
            })

            _logger.info(
                "LEAVE EMAIL: Submission email sent successfully. "
                "Leave ID=%s | Mail ID=%s",
                rec.id,
                mail.id,
            )

    @api.constrains('holiday_status_id', 'request_date_from', 'request_date_to')
    def _check_rh_leave_rules(self):
        for rec in self:

            # Apply only for RH
            if not rec.holiday_status_id or rec.holiday_status_id.time_off_code != 'RH':
                continue

            # =========================
            # RULE 1: ONLY 1 DAY
            # =========================
            if rec.request_date_from != rec.request_date_to:
                raise ValidationError("RH leave can only be applied for 1 day.")

            # =========================
            # RULE 2: ONLY OPTIONAL HOLIDAY DATE
            # =========================
            optional_holiday = self.env['l10n.in.hr.leave.optional.holiday'].search([
                ('date', '=', rec.request_date_from),
                ('company_id', '=', rec.company_id.id)
            ], limit=1)

            if not optional_holiday:
                raise ValidationError(
                    "RH leave can only be applied on Optional Holiday dates."
                )

            # =========================
            # RULE 3: ADVANCE NOTICE (RH)
            # RH must be applied at least 3 days before the leave date.
            # =========================
            if rec.request_date_from:
                try:
                    days_diff = (rec.request_date_from - date.today()).days
                    if days_diff < 3:
                        raise ValidationError(
                            "RH leave must be applied at least 3 days before the leave date.You can apply for LWP for the same."
                        )
                except TypeError:
                    # If dates are invalid or None, let other validations handle it
                    pass

    @api.constrains(
        'holiday_status_id',
        'request_date_from',
        'request_date_to'
    )
    def _check_el_leave_rules(self):
        """
        Enforce EL (Earned Leave) application window:
        EL must normally be applied at least 7 days before
        the leave start date.
        Automatic EL conversion from Sick Leave is exempted
        from this advance-notice rule.
        """
        for rec in self:
            if self.env.context.get('skip_el_advance_check'):
                continue

            if not rec.holiday_status_id:
                continue

            code = (
                getattr(rec.holiday_status_id, 'time_off_code', False)
                or getattr(rec.holiday_status_id, 'leave_code', False)
                or getattr(rec.holiday_status_id, 'code', False)
                or ''
            ).strip().upper()

            if code != 'EL':
                continue

            if rec.request_date_from:
                try:
                    days_diff = (
                        rec.request_date_from - date.today()
                    ).days

                    if days_diff < 7:
                        raise ValidationError(
                            _(
                                "EL leave must be applied at least "
                                "7 days before the leave start date."
                            )
                        )
                except TypeError:
                    pass

    @api.constrains('holiday_status_id', 'request_date_from', 'request_date_to')
    def _check_ml_sl_al_rules(self):
        """
        Enforce advance notice rules for Maternity (ML), Surrogacy (SL), and Adoption (AL):
        - ML: at least 60 days (approx. 2 months) before start
        - SL: at least 28 days before start
        - AL: at least 28 days before start
        """
        for rec in self:
            if not rec.holiday_status_id or not rec.request_date_from:
                continue
            code = getattr(rec.holiday_status_id, 'time_off_code', False) or ''
            code = (code or '').strip().upper()

            try:
                days_diff = (rec.request_date_from - date.today()).days
            except Exception:
                days_diff = None

            if code == 'ML':
                if days_diff is None or days_diff < 60:
                    raise ValidationError(
                        "Maternity Leave (ML) must be applied at least 2 months (60 days) before the leave start date."
                    )

            if code == 'SL':
                if days_diff is None or days_diff < 28:
                    raise ValidationError(
                        "Surrogacy Leave (SL) must be applied at least 4 weeks (28 days) before the leave start date."
                    )

            if code == 'AL':
                if days_diff is None or days_diff < 28:
                    raise ValidationError(
                        "Adoption Leave (AL) must be applied at least 4 weeks (28 days) before the leave start date."
                    )


    compensation_required = fields.Boolean(
        string="Compensation Required",
        compute="_compute_compensation_required",
        store=True,
        readonly=True,
    )

    compensation_date = fields.Date(
        string="Compensation Date",
        help=(
            "For Earned Leave taken on Tuesday, Wednesday or Thursday, "
            "select Monday or Friday of the same week as the compensation date."
        ),
    )


    @api.depends("employee_id", "request_date_from", "holiday_status_id")
    def _compute_compensation_required(self):
        for leave in self:
            leave_type = leave.holiday_status_id

            code = (
                getattr(leave_type, "time_off_code", False)
                or getattr(leave_type, "leave_code", False)
                or getattr(leave_type, "code", False)
                or ""
            ).strip().upper()
            if code == "HD":
                leave.compensation_required = False
                continue
            if leave.is_hd_leave_origin or code == "HD":
                leave.compensation_required = False
                continue

            leave.compensation_required = (
                leave._is_compensation_applicable_leave()
                and leave._is_mandatory_wfo_day()
            )

    def _is_compensation_applicable_leave(self):
        """Return True for leave types that require compensation."""
        self.ensure_one()

        leave_type = self.holiday_status_id

        code = (
            getattr(leave_type, "code", False)
            or getattr(leave_type, "leave_code", False)
            or getattr(leave_type, "time_off_code", False)
            or ""
        ).strip().upper()

        if code in ("EL", "SICK"):
            return True

        return (leave_type.name or "").strip().upper() in (
            "EL",
            "EARNED LEAVE",
            "SICK",
            "SICK LEAVE",
        )

    def _is_mandatory_wfo_day(self):
        """
        Tuesday = 1
        Wednesday = 2
        Thursday = 3

        Monday = 0
        Friday = 4
        """
        self.ensure_one()

        if not self.request_date_from:
            return False

        return self.request_date_from.weekday() in (1, 2, 3)

    # ==========================================================
    # EMPLOYEE WEEKDAY LOCATION
    # ==========================================================

    def _get_employee_day_location(self, employee, check_date):
        """Return the employee's configured location for a particular day."""

        weekday_location_fields = {
            0: "monday_location_id",
            1: "tuesday_location_id",
            2: "wednesday_location_id",
            3: "thursday_location_id",
            4: "friday_location_id",
            5: "saturday_location_id",
            6: "sunday_location_id",
        }

        field_name = weekday_location_fields.get(check_date.weekday())

        if not field_name:
            return False

        if field_name not in employee._fields:
            return False

        return employee[field_name]


    def _validate_compensation_date(self):
        for leave in self:

            if not leave.compensation_required:
                continue

            if not leave.compensation_date:
                raise ValidationError(
                    _(
                        "Compensation is required because you are applying "
                        "%s on a mandatory WFO day. "
                        "Please select a compensation date."
                    )
                    % leave.holiday_status_id.name
                )

            leave_date = leave.request_date_from
            compensation_date = leave.compensation_date

            # ==========================================================
            # COMPENSATION DATE WINDOW
            # Allow compensation from 7 days before the leave date
            # until 7 days after the leave date.
            # ==========================================================
            min_allowed_date = self._get_working_day_before(
                leave_date,
                7,
            )

            max_allowed_date = self._get_working_day_after(
                leave.request_date_to,
                7,
            )
            if not (
                min_allowed_date
                <= compensation_date
                <= max_allowed_date
            ):
                raise ValidationError(
                    _(
                        "The compensation date must be within 7 days "
                        "before or 7 days after the leave period.\n\n"
                        "Allowed period: %s to %s."
                    )
                    % (
                        min_allowed_date,
                        max_allowed_date,
                    )
                )

            # ==========================================================
            # ONLY MONDAY OR FRIDAY
            # Monday = 0
            # Friday = 4
            # ==========================================================
            if compensation_date.weekday() not in (0, 4):
                raise ValidationError(
                    _(
                        "Compensation can only be completed on "
                        "Monday or Friday."
                    )
                )

            # ==========================================================
            # CANNOT BE SAME AS LEAVE PERIOD
            # ==========================================================
            if (
                leave.request_date_from
                <= compensation_date
                <= leave.request_date_to
            ):
                raise ValidationError(
                    _(
                        "The compensation date cannot fall "
                        "within the leave period."
                    )
                )

            # ==========================================================
            # COMPENSATION DATE MUST HAVE WFO LOCATION
            # ==========================================================
            compensation_location = leave._get_employee_day_location(
                leave.employee_id,
                compensation_date,
            )

            if not compensation_location:
                raise ValidationError(
                    _(
                        "No work location is configured for %s on %s. "
                        "Please configure the employee's work location "
                        "before selecting this compensation date."
                    )
                    % (
                        leave.employee_id.name,
                        compensation_date,
                    )
                )

            # ==========================================================
            # COMPENSATION DATE CANNOT ALREADY HAVE LEAVE
            # ==========================================================
            existing_leave = self.env["hr.leave"].search(
                [
                    ("employee_id", "=", leave.employee_id.id),
                    ("id", "!=", leave.id),
                    ("state", "not in", ("cancel", "refuse")),
                    ("request_date_from", "<=", compensation_date),
                    ("request_date_to", ">=", compensation_date),
                ],
                limit=1,
            )

            if existing_leave:
                raise ValidationError(
                    _(
                        "The selected compensation date %s already has "
                        "a leave request for %s. Please select another "
                        "compensation date."
                    )
                    % (
                        compensation_date,
                        leave.employee_id.name,
                    )
                )
    def _get_working_day_before(self, date_value, working_days):
        current_date = date_value
        days_count = 0

        while days_count < working_days:
            current_date -= timedelta(days=1)

            if current_date.weekday() < 5:
                days_count += 1

        return current_date


    def _get_working_day_after(self, date_value, working_days):
        current_date = date_value
        days_count = 0

        while days_count < working_days:
            current_date += timedelta(days=1)

            if current_date.weekday() < 5:
                days_count += 1

        return current_date

    def action_confirm(self):
        """
        Submit the leave request and send the submission notification
        from HR Support to the employee's manager (and HR Support).
        """
        for leave in self:
            leave._validate_compensation_date()

        # This Odoo version's hr.leave has no base action_confirm() (a new
        # leave is created directly in the 'confirm' state, there is no
        # 'draft' state), so only defer to super() when it actually
        # exists instead of assuming a base implementation is present.
        super_action_confirm = getattr(super(), "action_confirm", None)
        if super_action_confirm:
            result = super_action_confirm()
        else:
            self.write({"state": "confirm"})
            result = True

        # Send our custom notification only after successful submission.
        for leave in self:
            leave._check_and_send_leave_notification()

        return result


    sick_leave_policy = fields.Boolean(
        string="Sick Leave Policy",
        compute="_compute_sick_leave_policy",
    )

    @api.depends("holiday_status_id")
    def _compute_sick_leave_policy(self):
        for leave in self:
            leave.sick_leave_policy = (
                (leave.holiday_status_id.leave_code or "").strip().upper()
                == "SICK"
            )

    # ---------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------

    def _get_leave_type_by_code(self, code):
        """Return the configured leave type for the current company."""
        hr_type = self.env["hr.leave.type"]

        # Build a safe domain depending on which identifying fields exist
        fields = hr_type._fields

        if "time_off_code" in fields and "leave_code" in fields:
            domain = [
                "|",
                ("time_off_code", "=", code),
                ("leave_code", "=", code),
                "|",
                ("company_id", "=", False),
                ("company_id", "=", self.env.company.id),
            ]
        elif "time_off_code" in fields:
            domain = [
                ("time_off_code", "=", code),
                "|",
                ("company_id", "=", False),
                ("company_id", "=", self.env.company.id),
            ]
        elif "leave_code" in fields:
            domain = [
                ("leave_code", "=", code),
                "|",
                ("company_id", "=", False),
                ("company_id", "=", self.env.company.id),
            ]
        else:
            # Fallback: search by name (case-insensitive contains)
            return hr_type.search(
                [
                    ("name", "ilike", code),
                    "|",
                    ("company_id", "=", False),
                    ("company_id", "=", self.env.company.id),
                ],
                limit=1,
            )

        return hr_type.search(domain, limit=1)

    def _get_el_balance(self, employee, date_from=None):
        """
        Return the employee's current EL virtual remaining balance.

        Odoo 19 uses allocation data / virtual_remaining_leaves
        for available time-off calculations.
        """
        el_type = self._get_leave_type_by_code("EL")

        if not el_type:
            raise ValidationError(
                _(
                    "Earned Leave (EL) time off type is not configured.\n"
                    "Please configure a Time Off Type with code EL."
                )
            )

        date_from = date_from or fields.Date.context_today(self)

        allocation_data = el_type.get_allocation_data(
            employee,
            date_from,
        )

        if not allocation_data:
            return 0.0

        employee_data = allocation_data.get(employee)

        if not employee_data:
            return 0.0

        total_balance = 0.0

        for item in employee_data:
            # item may be a (allocation, values) tuple, or a dict-like structure
            allocation = None
            allocation_values = None

            if isinstance(item, (list, tuple)):
                if len(item) >= 2:
                    allocation, allocation_values = item[0], item[1]
                else:
                    continue
            elif isinstance(item, dict):
                allocation_values = item
                allocation = item.get("allocation") or item.get("allocation_id")
            else:
                # unknown structure, skip
                continue

            if allocation:
                if (not getattr(allocation, 'date_to', None)
                        or allocation.date_to >= date_from):
                    total_balance += allocation_values.get(
                        "virtual_remaining_leaves",
                        0.0,
                    )

        return max(total_balance, 0.0)

    def _get_working_days_between(self, employee, date_from, date_to):
        """
        Return working dates between two dates according to
        the employee's working calendar.
        """
        calendar = employee.resource_calendar_id

        if not calendar:
            calendar = self.env.company.resource_calendar_id

        if not calendar:
            return []

        start_datetime = fields.Datetime.to_datetime(date_from)
        end_datetime = fields.Datetime.to_datetime(date_to) + timedelta(
            days=1
        )

        work_data = employee._get_work_days_data(
            start_datetime,
            end_datetime,
        )

        return work_data

    # ---------------------------------------------------------
    # Validation
    # ---------------------------------------------------------

    def _check_sick_leave_policy(self):
        """
        Apply the BXI Sick Leave policy.

        Rules:
            1. Sick Leave requires EL balance.
            2. Available EL is consumed first.
            3. If EL is insufficient, remaining days become LWP.
            4. If no EL is available, entire request becomes LWP.
            5. Sick Leave > 1 day requires attachment.
            6. Automatic EL conversion bypasses the normal
            EL advance-notice validation.
        """

        # Prevent recursive processing when this method itself creates
        # an LWP record.
        if self.env.context.get('skip_sick_leave_policy'):
            return

        for leave in self:

            if not leave.employee_id:
                continue

            # ---------------------------------------------------------
            # Identify Sick Leave
            # ---------------------------------------------------------

            leave_code = (
                getattr(leave.holiday_status_id, 'code', False)
                or getattr(leave.holiday_status_id, 'leave_code', False)
                or getattr(leave.holiday_status_id, 'time_off_code', False)
                or ''
            ).strip().upper()

            if leave_code != 'SICK':
                continue

            if not leave.request_date_from or not leave.request_date_to:
                continue

            if not leave.is_sick_leave_origin:
                leave.with_context(
                    skip_sick_leave_policy=True
                ).write({
                    'is_sick_leave_origin': True,
                })

            # self._validate_sick_leave_monthly_limit(leave)

            req_days = float(leave.number_of_days or 0.0)

            if req_days > 1:
                has_attachment = bool(leave.attachment_ids)
                if 'supported_attachment_ids' in leave._fields:
                    has_attachment = (
                        has_attachment
                        or bool(leave.supported_attachment_ids)
                    )
                if not has_attachment:
                    raise ValidationError(
                        _(
                            "Attachment Required\n\n"
                            "Sick Leave for more than 1 day requires "
                            "supporting documentation.\n\n"
                            "Please attach the required document before "
                            "submitting the request."
                            "For sick leave of more than one day, all the following documents are mandatory:\n"
                            "1) Medical Certificate issued by a Registered Medical Practitioner\n"
                            "2) Pharmacy Invoice / Medicine Purchase Bill.\n"
                            "3) Bank Transaction Proof / UPI (GPay) Payment Receipt for the medicine purchase"
                        )
                    )

            if req_days <= 0:
                continue

            if not leave.request_date_from or not leave.request_date_to:
                continue

            # ---------------------------------------------------------
            # Get EL and LWP leave types
            # ---------------------------------------------------------

            el_type = self._get_leave_type_by_code("EL")
            lwp_type = self._get_leave_type_by_code("LWP")

            if not el_type:
                raise ValidationError(
                    _(
                        "Earned Leave (EL) time off type is not configured.\n"
                        "Please configure a Time Off Type with code EL."
                    )
                )

            if not lwp_type:
                raise ValidationError(
                    _(
                        "LWP time off type is not configured.\n"
                        "Please configure a Time Off Type with code LWP."
                    )
                )

            # ---------------------------------------------------------
            # Get current EL balance
            # ---------------------------------------------------------

            el_balance = self._get_el_balance(
                leave.employee_id,
                leave.request_date_from,
            )

            # We only consume complete EL days.
            usable_el_days = min(
                int(el_balance),
                int(req_days)
            )

            # ---------------------------------------------------------
            # CASE 1:
            # No EL available -> Entire Sick Leave becomes LWP
            # ---------------------------------------------------------

            if usable_el_days <= 0:

                leave.with_context(
                    skip_sick_leave_policy=True
                ).write({
                    'holiday_status_id': lwp_type.id,
                })

                continue

            # ---------------------------------------------------------
            # Save ORIGINAL dates before changing the current leave
            # ---------------------------------------------------------

            original_start_date = leave.request_date_from
            original_end_date = leave.request_date_to
            original_name = leave.name or _('Sick Leave')

            # ---------------------------------------------------------
            # CASE 2:
            # EL fully covers Sick Leave
            #
            # Example:
            # Sick = 3 days
            # EL    = 3 days
            #
            # Result:
            # 3 days EL
            # ---------------------------------------------------------

            if usable_el_days >= req_days:

                leave.with_context(
                    skip_sick_leave_policy=True,
                    skip_el_advance_check=True,
                ).write({
                    'holiday_status_id': el_type.id,
                })

                continue

            # ---------------------------------------------------------
            # CASE 3:
            # Partial EL + LWP
            #
            # Example:
            # Sick = 3
            # EL   = 1
            #
            # Result:
            # Day 1 = EL
            # Day 2 = LWP
            # Day 3 = LWP
            # ---------------------------------------------------------

            el_days = usable_el_days
            lwp_days = req_days - el_days

            # ---------------------------------------------------------
            # Calculate date ranges
            # ---------------------------------------------------------

            el_start_date = original_start_date

            el_end_date = (
                el_start_date
                + timedelta(days=el_days - 1)
            )

            lwp_start_date = el_end_date + timedelta(days=1)
            lwp_end_date = original_end_date

            # ---------------------------------------------------------
            # Update ORIGINAL record to EL
            # ---------------------------------------------------------

            leave.with_context(
                skip_sick_leave_policy=True,
                skip_el_advance_check=True,
            ).write({
                'holiday_status_id': el_type.id,
                'request_date_from': el_start_date,
                'request_date_to': el_end_date,
                'number_of_days': el_days,
            })

            # ---------------------------------------------------------
            # Create remaining LWP record
            # ---------------------------------------------------------

            lwp_vals = {
                'name': (
                    f"{original_name} (LWP)"
                ),
                'employee_id': leave.employee_id.id,
                'holiday_status_id': lwp_type.id,
                'request_date_from': lwp_start_date,
                'request_date_to': lwp_end_date,
                'number_of_days': lwp_days,
                'company_id': leave.company_id.id,
                'is_sick_leave_origin': True,
            }

            # ---------------------------------------------------------
            # Copy attachments to LWP if available
            # ---------------------------------------------------------

            if leave.attachment_ids:
                lwp_vals['attachment_ids'] = [
                    (6, 0, leave.attachment_ids.ids)
                ]

            self.env['hr.leave'].with_context(
                skip_sick_leave_policy=True
            ).create(lwp_vals)

    # def _validate_sick_leave_monthly_limit(self, leave):
    #     """
    #     BXI Sick Leave monthly limit.

    #     Maximum Sick Leave allowed:
    #         2 days per calendar month.

    #     Pending, approved and validated Sick Leave requests are counted.
    #     Refused and cancelled requests are ignored.

    #     The current leave record is excluded from the existing leave search
    #     and its requested days are then added separately.
    #     """

    #     MONTHLY_SICK_LIMIT = 2.0

    #     if not leave.employee_id:
    #         return

    #     if not leave.request_date_from or not leave.request_date_to:
    #         return

    #     start_date = leave.request_date_from
    #     end_date = leave.request_date_to

    #     if start_date > end_date:
    #         raise ValidationError(
    #             _(
    #                 "Invalid Sick Leave dates.\n"
    #                 "The start date cannot be after the end date."
    #             )
    #         )

    #     # ---------------------------------------------------------
    #     # Collect every calendar month touched by this request
    #     # ---------------------------------------------------------

    #     current_month = start_date.replace(day=1)
    #     months = []

    #     while current_month <= end_date:
    #         months.append(current_month)

    #         if current_month.month == 12:
    #             current_month = current_month.replace(
    #                 year=current_month.year + 1,
    #                 month=1,
    #                 day=1,
    #             )
    #         else:
    #             current_month = current_month.replace(
    #                 month=current_month.month + 1,
    #                 day=1,
    #             )

    #     # ---------------------------------------------------------
    #     # Find existing Sick Leave records
    #     # ---------------------------------------------------------

    #     sick_domain = [
    #         ('employee_id', '=', leave.employee_id.id),
    #         ('holiday_status_id.code', '=', 'SICK'),
    #         ('state', 'not in', ['cancel', 'refuse']),
    #         ('request_date_from', '!=', False),
    #         ('request_date_to', '!=', False),
    #     ]

    #     # Do not count the current record again if it already exists.
    #     if leave.id:
    #         sick_domain.append(('id', '!=', leave.id))

    #     existing_sick_leaves = self.env['hr.leave'].search(sick_domain)

    #     # ---------------------------------------------------------
    #     # Check each calendar month separately
    #     # ---------------------------------------------------------

    #     for month_start in months:

    #         if month_start.month == 12:
    #             next_month = month_start.replace(
    #                 year=month_start.year + 1,
    #                 month=1,
    #                 day=1,
    #             )
    #         else:
    #             next_month = month_start.replace(
    #                 month=month_start.month + 1,
    #                 day=1,
    #             )

    #         month_end = next_month - timedelta(days=1)

    #         # -----------------------------------------------------
    #         # Days from CURRENT Sick Leave falling in this month
    #         # -----------------------------------------------------

    #         current_start = max(start_date, month_start)
    #         current_end = min(end_date, month_end)

    #         current_days = 0

    #         if current_start <= current_end:
    #             current_days = (
    #                 current_end - current_start
    #             ).days + 1

    #         # -----------------------------------------------------
    #         # Existing Sick Leave days in this month
    #         # -----------------------------------------------------

    #         existing_days = 0.0

    #         for existing_leave in existing_sick_leaves:

    #             existing_start = existing_leave.request_date_from
    #             existing_end = existing_leave.request_date_to

    #             if not existing_start or not existing_end:
    #                 continue

    #             overlap_start = max(
    #                 existing_start,
    #                 month_start,
    #             )

    #             overlap_end = min(
    #                 existing_end,
    #                 month_end,
    #             )

    #             if overlap_start <= overlap_end:
    #                 existing_days += (
    #                     overlap_end - overlap_start
    #                 ).days + 1

    #         total_sick_days = existing_days + current_days

    #         # -----------------------------------------------------
    #         # Monthly limit
    #         # -----------------------------------------------------

    #         if total_sick_days > MONTHLY_SICK_LIMIT:

    #             month_name = month_start.strftime('%B %Y')

    #             raise ValidationError(
    #                 _(
    #                     "Sick Leave Limit Exceeded\n\n"
    #                     "You can take a maximum of 2 Sick Leave "
    #                     "days in a calendar month.\n\n"
    #                     "Month: %(month)s\n"
    #                     "Existing Sick Leave: %(existing).1f day(s)\n"
    #                     "Requested Sick Leave: %(requested).1f day(s)\n"
    #                     "Total Sick Leave: %(total).1f day(s)\n"
    #                     "Maximum Allowed: 2 days"
    #                 )
    #                 % {
    #                     'month': month_name,
    #                     'existing': existing_days,
    #                     'requested': current_days,
    #                     'total': total_sick_days,
    #                 }
    #             )
            
    def _check_sick_leave_monthly_duplicate(self, employee_id, leave_type_id, request_date_from):
        """Prevent more than one original Sick Leave request per employee per month."""

        if not employee_id or not leave_type_id or not request_date_from:
            return

        leave_type = self.env["hr.leave.type"].browse(leave_type_id)

        code = (
            getattr(leave_type, "code", False)
            or getattr(leave_type, "leave_code", False)
            or getattr(leave_type, "time_off_code", False)
            or ""
        ).strip().upper()

        if code != "SICK":
            return

        start_date = fields.Date.to_date(request_date_from)
        month_start = start_date.replace(day=1)

        if start_date.month == 12:
            next_month = start_date.replace(
                year=start_date.year + 1,
                month=1,
                day=1,
            )
        else:
            next_month = start_date.replace(
                month=start_date.month + 1,
                day=1,
            )

        existing_leave = self.env["hr.leave"].search([
            ("employee_id", "=", employee_id),
            ("is_sick_leave_origin", "=", True),
            ("request_date_from", ">=", month_start),
            ("request_date_from", "<", next_month),
            ("state", "not in", ["cancel", "refuse"]),
        ], limit=1)

        if existing_leave:
            raise ValidationError(_(
                "Sick Leave Already Exists!\n\n"
                "Only one Sick Leave request is allowed per employee "
                "per calendar month.\n"
                "An existing request has already used this month's "
                "Sick Leave eligibility."
            ))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('skip_notice_period_lwp'):
            for vals in vals_list:
                employee = self.env['hr.employee'].browse(
                    vals.get('employee_id')
                )

                if not self.env.context.get('skip_notice_period_lwp'):
                    for vals in vals_list:
                        employee = self.env['hr.employee'].browse(
                            vals.get('employee_id')
                        )
                        leave_type = self.env['hr.leave.type'].browse(
                            vals.get('holiday_status_id')
                        )

                        self._get_notice_period_lwp_values(
                            employee,
                            vals.get('request_date_from') or vals.get('date_from'),
                            vals.get('request_date_to') or vals.get('date_to'),
                            leave_type=leave_type,
                        )

        # Existing Sick Leave duplicate validation.
        if not self.env.context.get("skip_sick_leave_policy"):
            for vals in vals_list:
                self._check_sick_leave_monthly_duplicate(
                    vals.get("employee_id"),
                    vals.get("holiday_status_id"),
                    vals.get("request_date_from") or vals.get("date_from"),
                )

        leaves = super(
            HrEmployeeLeave,
            self.with_context(skip_notice_period_lwp=True)
        ).create(vals_list)

        if not self.env.context.get("skip_sick_leave_policy"):
            leaves._check_sick_leave_policy()
        if not self.env.context.get("skip_hd_leave_policy"):
            leaves._check_hd_leave_policy()

        leaves._validate_compensation_date()

        if not self.env.context.get("skip_leave_submission_email"):
            for leave in leaves:
                if leave.state not in ("draft", "cancel", "refuse"):
                    leave._check_and_send_leave_notification()

        return leaves

    # ---------------------------------------------------------
    # Write
    # ---------------------------------------------------------

    def write(self, vals):
        vals = vals.copy()
        notice_check_fields = {
            'employee_id',
            'holiday_status_id',
            'request_date_from',
            'request_date_to',
            'date_from',
            'date_to',
        }
        if (
            notice_check_fields.intersection(vals)
            and not self.env.context.get('skip_notice_period_lwp')
        ):
            for leave in self:
                employee = self.env['hr.employee'].browse(
                    vals.get('employee_id', leave.employee_id.id)
                )

                leave_type = self.env['hr.leave.type'].browse(
                    vals.get('holiday_status_id', leave.holiday_status_id.id)
                )

                date_from = vals.get(
                    'request_date_from',
                    vals.get('date_from', leave.request_date_from)
                )
                date_to = vals.get(
                    'request_date_to',
                    vals.get('date_to', leave.request_date_to)
                )

                self._get_notice_period_lwp_values(
                    employee,
                    date_from,
                    date_to,
                    leave_type=leave_type,
                )

        result = super(
            HrEmployeeLeave,
            self.with_context(skip_notice_period_lwp=True)
        ).write(vals)

        fields_to_check = {
            "employee_id",
            "holiday_status_id",
            "request_date_from",
            "request_date_to",
            "attachment_ids",
            "supported_attachment_ids",
            "compensation_date",
        }

        if (
            fields_to_check.intersection(vals)
            and not self.env.context.get("skip_sick_leave_policy")
        ):
            self._check_sick_leave_policy()
        if (
            {
                "employee_id",
                "holiday_status_id",
                "request_date_from",
                "request_date_to",
                "request_unit_half",
            }.intersection(vals)
            and not self.env.context.get("skip_hd_leave_policy")
        ):
            self._check_hd_leave_policy()

        self._validate_compensation_date()

        # Fallback for standard/custom flows that change the leave state
        # through write() instead of calling our action_confirm().
        if (
            "state" in vals
            and not self.env.context.get("skip_leave_submission_email")
        ):
            for leave in self:
                if (
                    leave.state not in ("draft", "cancel", "refuse")
                    and not leave.is_submission_email_sent
                ):
                    leave._check_and_send_leave_notification()

        return result
    
    @api.constrains('employee_id','holiday_status_id','request_date_from',)
    def _check_one_sick_leave_record_per_month(self):
        for leave in self:
            if not leave.employee_id or not leave.request_date_from:
                continue

            code = (
                getattr(leave.holiday_status_id, 'code', False)
                or getattr(leave.holiday_status_id, 'leave_code', False)
                or getattr(leave.holiday_status_id, 'time_off_code', False)
                or ''
            ).strip().upper()

            if code != 'SICK':
                continue

            start_date = leave.request_date_from
            month_start = start_date.replace(day=1)

            if start_date.month == 12:
                next_month = start_date.replace(
                    year=start_date.year + 1,
                    month=1,
                    day=1,
                )
            else:
                next_month = start_date.replace(
                    month=start_date.month + 1,
                    day=1,
                )

            existing_leave = self.env['hr.leave'].search([
                ('employee_id', '=', leave.employee_id.id),
                ('id', '!=', leave.id),
                ('is_sick_leave_origin', '=', True),
                ('request_date_from', '>=', month_start),
                ('request_date_from', '<', next_month),
                ('state', 'not in', ['cancel', 'refuse']),
            ], limit=1)

            if existing_leave:
                raise ValidationError(_(
                    "Sick Leave Already Exists\n\n"
                    "Only one Sick Leave request is allowed per employee "
                    "per calendar month. Your existing request has already "
                    "used this month's Sick Leave eligibility."
                ))

    is_hd_leave_type = fields.Boolean(
        string="Is Half-Day Leave Type",
        compute="_compute_is_hd_leave_type",
    )

    @api.depends("holiday_status_id")
    def _compute_is_hd_leave_type(self):
        for leave in self:
            leave_type = leave.holiday_status_id
            code = (
                getattr(leave_type, "time_off_code", False)
                or getattr(leave_type, "leave_code", False)
                or getattr(leave_type, "code", False)
                or ""
            ).strip().upper()

            leave.is_hd_leave_type = code == "HD"

    is_hd_leave_origin = fields.Boolean(
        string="Original Half-Day Leave Request",
        default=False,
        copy=False,
        index=True,
    )

    hd_attendance_hours = fields.Float(
        string="Attendance Hours",
        compute="_compute_hd_attendance_hours",
        digits=(16, 2),
        readonly=True,
    )
    original_leave_category = fields.Char(
        string="Original Leave Type",
        compute="_compute_original_leave_category",
        store=True,
    )
    @api.depends(
        "is_sick_leave_origin",
        "is_hd_leave_origin",
        "holiday_status_id"
    )
    def _compute_original_leave_category(self):
        for leave in self:
            if leave.is_sick_leave_origin:
                leave.original_leave_category = "Sick Leave"
            elif leave.is_hd_leave_origin:
                leave.original_leave_category = "Half-Day Leave"
            else:
                leave.original_leave_category = (
                    leave.holiday_status_id.name or ""
                )

    def _get_hd_attendance_hours(self):
        """Return completed attendance hours for the requested leave date."""
        self.ensure_one()
        if not self.employee_id or not self.request_date_from:
            return 0.0
        attendance_model = self.env["hr.attendance"]
        day_start = fields.Datetime.to_datetime(
            self.request_date_from
        )
        day_end = day_start + timedelta(days=1)
        attendances = attendance_model.search([
            ("employee_id", "=", self.employee_id.id),
            ("check_in", ">=", day_start),
            ("check_in", "<", day_end),
            ("check_out", "!=", False),
        ])
        return sum(attendances.mapped("worked_hours"))

    @api.depends(
        "employee_id",
        "request_date_from",
        "holiday_status_id",
    )
    def _compute_hd_attendance_hours(self):
        for leave in self:
            if leave.employee_id and leave.request_date_from:
                leave.hd_attendance_hours = (
                    leave._get_hd_attendance_hours()
                )
            else:
                leave.hd_attendance_hours = 0.0

    def _check_hd_leave_policy(self):
        if self.env.context.get("skip_hd_leave_policy"):
            return

        for leave in self:
            if not leave.employee_id or not leave.holiday_status_id:
                continue

            # Process only Half-Day leave requests.
            leave_type = leave.holiday_status_id
            code = (
                getattr(leave_type, "time_off_code", False)
                or getattr(leave_type, "leave_code", False)
                or getattr(leave_type, "code", False)
                or ""
            ).strip().upper()

            if code != "HD":
                continue

            if not leave.request_date_from or not leave.request_date_to:
                continue

            if leave.request_date_from != leave.request_date_to:
                raise ValidationError(
                    _("Half-Day Leave must be requested for one date only.")
                )

            if not leave.request_unit_half:
                raise ValidationError(
                    _("Please select the Half-Day option for this request.")
                )

            # Validate completed attendance.
            attendance_hours = leave._get_hd_attendance_hours()

            if attendance_hours < 3.5:
                raise ValidationError(
                    _(
                        "Half-Day Leave requires at least 5 completed "
                        "attendance hours on the selected date. "
                        "Recorded hours: %.2f"
                    ) % attendance_hours
                )

            # Allow only one original half-day request per month.
            month_start = leave.request_date_from.replace(day=1)

            if month_start.month == 12:
                next_month = month_start.replace(
                    year=month_start.year + 1,
                    month=1,
                    day=1,
                )
            else:
                next_month = month_start.replace(
                    month=month_start.month + 1,
                    day=1,
                )

            existing_leave = self.env["hr.leave"].search([
                ("employee_id", "=", leave.employee_id.id),
                ("is_hd_leave_origin", "=", True),
                ("request_date_from", ">=", month_start),
                ("request_date_from", "<", next_month),
                ("state", "not in", ("cancel", "refuse")),
                ("id", "!=", leave.id),
            ], limit=1)

            if existing_leave:
                raise ValidationError(
                    _(
                        "Only one Half-Day Leave request is allowed "
                        "per employee per calendar month."
                    )
                )

            # Find the configured EL and LWP types.
            el_type = leave._get_leave_type_by_code("EL")
            lwp_type = leave._get_leave_type_by_code("LWP")

            if not el_type:
                raise ValidationError(
                    _("Earned Leave (EL) is not configured.")
                )

            if not lwp_type:
                raise ValidationError(
                    _("Leave Without Pay (LWP) is not configured.")
                )
            el_balance = leave._get_el_balance(
                leave.employee_id,
                leave.request_date_from,
            )
            target_type = (
                el_type if el_balance >= 0.5 else lwp_type
            )
            leave.with_context(
                skip_hd_leave_policy=True,
                skip_el_advance_check=True,
                internal_hd_conversion=True,
            ).write({
                "is_hd_leave_origin": True,
                "holiday_status_id": target_type.id,
                "request_unit_half": True,
            })

    @api.constrains(
        "holiday_status_id",
        "request_unit_half",
        "request_unit_hours",
        "request_date_from",
        "request_date_to",
        "number_of_days",
        "is_hd_leave_origin",
    )
    def _check_el_lwp_full_day_only(self):
        """Allow EL and LWP requests for both half days and full days."""
        for leave in self:
            if not leave.holiday_status_id:
                continue

            code = (
                getattr(leave.holiday_status_id, "time_off_code", False)
                or getattr(leave.holiday_status_id, "leave_code", False)
                or getattr(leave.holiday_status_id, "code", False)
                or ""
            ).strip().upper()

            if code not in ("EL", "LWP"):
                continue

            # EL and LWP can be requested for half or full days.
            # Do not reject request_unit_half=True here.
            # Keep any separate hourly-request restriction only if
            # your policy explicitly prohibits hourly EL/LWP requests.
    def _get_approved_notice_period(self, employee, date_from=None, date_to=None):
        """Find an approved resignation whose notice period overlaps the dates."""
        if not employee:
            return self.env["employee.resignation"]
        date_from = (
            fields.Date.to_date(date_from)
            if date_from
            else fields.Date.context_today(self)
        )
        date_to = (
            fields.Date.to_date(date_to)
            if date_to
            else date_from
        )
        if date_from > date_to:
            date_from, date_to = date_to, date_from
        return self.env["employee.resignation"].sudo().search([
            ("employee_id", "=", employee.id),
            ("state", "=", "approved"),
            ("notice_period_start_date", "<=", date_to),
            ("notice_period_end_date", ">=", date_from),
        ], limit=1)
    
    def _get_notice_period_lwp_type(self, employee):
        """Find the LWP leave type for the employee's company."""
        return self.env['hr.leave.type'].search([
            ('time_off_code', '=', 'LWP'),
            '|',
            ('company_id', '=', False),
            ('company_id', '=', employee.company_id.id),
        ], limit=1)


    def _get_notice_period_lwp_values(self, employee, date_from, date_to,leave_type=None):
        if not employee or not date_from or not date_to:
            return False

        date_from = fields.Date.to_date(date_from)
        date_to = fields.Date.to_date(date_to)

        resignation = self.env["employee.resignation"].sudo().search([
            ("employee_id", "=", employee.id),
            ("state", "=", "approved"),
            ("notice_period_start_date", "<=", date_to),
            ("notice_period_end_date", ">=", date_from),
        ], limit=1)

        if not resignation:
            return False

        if leave_type:
            code = (
                getattr(leave_type, "time_off_code", False)
                or getattr(leave_type, "leave_code", False)
                or getattr(leave_type, "code", False)
                or ""
            ).strip().upper()

            if code != "LWP":
                raise ValidationError(_(
                    "Notice Period Policy\n\n"
                    "You are currently serving notice period. "
                    "You are only allowed to apply for Leave Without Pay (LWP). "
                    "Other leave types are not permitted."
                ))
        return True