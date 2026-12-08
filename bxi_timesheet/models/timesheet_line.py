# -*- coding: utf-8 -*-
import pytz

from odoo.exceptions import UserError, ValidationError

from odoo import models, fields, api, _
from odoo.exceptions import UserError
from datetime import date, datetime, time, timedelta

# Threshold for role band applicability (inclusive lower bound)
ROLE_BAND_THRESHOLD = 8


class AccountAnalyticLine(models.Model):
    """
    Inherits Odoo's standard timesheet line to add approval states, actions,
    and past week locking constraints.
    """
    _inherit = 'account.analytic.line'

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('refused', 'Refused')
    ], string='Approval Status', default='draft', required=True, copy=False, index=True)

    remarks = fields.Text(string='Manager Remarks', copy=False)

    timesheet_category_id = fields.Many2one(
        'timesheet.category',
        string='Category (L1)',
        index=True
    )
    timesheet_activity_id = fields.Many2one(
        'timesheet.activity',
        string='Activity (L2)',
        index=True
    )
    lead_id = fields.Many2one(
        'crm.lead',
        string='CRM Lead / Opportunity',
        index=True
    )
    l2_activity_name = fields.Char(
        string='Activity Name (L2)',
        compute='_compute_l2_activity_name',
        store=True
    )
    is_timesheet = fields.Boolean(
        string="Timesheet",
        compute="_compute_is_timesheet",
        search="_search_is_timesheet",
        store=True,
    )
    check_in_location = fields.Char(
        string="Check-in Location",
        compute="_compute_attendance_locations",
    )
    check_out_location = fields.Char(
        string="Check-out Location",
        compute="_compute_attendance_locations",
    )
    @api.depends('employee_id', 'date')
    def _compute_attendance_locations(self):
        Attendance = self.env['hr.attendance'].sudo()
        tz = pytz.timezone('Asia/Kolkata')

        for line in self:
            line.check_in_location = False
            line.check_out_location = False

            if not line.employee_id or not line.date:
                continue

            start_local = tz.localize(
                datetime.combine(line.date, time.min)
            )
            end_local = start_local + timedelta(days=1)

            start_utc = start_local.astimezone(
                pytz.UTC
            ).replace(tzinfo=None)

            end_utc = end_local.astimezone(
                pytz.UTC
            ).replace(tzinfo=None)

            attendances = Attendance.search([
                ('employee_id', '=', line.employee_id.id),
                ('check_in', '>=', start_utc),
                ('check_in', '<', end_utc),
            ], order='check_in asc')

            if attendances:
                # First attendance of the day
                line.check_in_location = (
                    attendances[0].in_location or ''
                )

                # Latest attendance having checkout
                checked_out = attendances.filtered(
                    lambda att: att.check_out
                )

                if checked_out:
                    latest = checked_out[-1]
                    line.check_out_location = (
                        latest.out_location or ''
                    )

    @api.depends('project_id', 'timesheet_category_id', 'timesheet_activity_id', 'employee_id')
    def _compute_is_timesheet(self):
        for line in self:
            line.is_timesheet = bool(
                line.project_id or
                line.timesheet_category_id or
                line.timesheet_activity_id or
                line.employee_id
            )

    def _search_is_timesheet(self, operator, value):
        positive = (operator == '=' and value) or (operator == '!=' and not value)
        domain = ['|', '|', '|',
                  ('project_id', '!=', False),
                  ('timesheet_category_id', '!=', False),
                  ('timesheet_activity_id', '!=', False),
                  ('employee_id', '!=', False)]
        return domain if positive else ['&', '&', '&',
                                        ('project_id', '=', False),
                                        ('timesheet_category_id', '=', False),
                                        ('timesheet_activity_id', '=', False),
                                        ('employee_id', '=', False)]

    @api.depends('employee_id', 'employee_id.user_id')
    def _compute_user_id(self):
        for line in self:
            if line.employee_id and line.employee_id.user_id:
                line.user_id = line.employee_id.user_id
            elif not line.user_id:
                line.user_id = self.env.user

    @api.depends('timesheet_activity_id', 'lead_id', 'project_id', 'task_id')
    def _compute_l2_activity_name(self):
        for rec in self:
            if rec.timesheet_activity_id:
                rec.l2_activity_name = rec.timesheet_activity_id.name
            elif rec.lead_id:
                rec.l2_activity_name = rec.lead_id.name or rec.lead_id.display_name
            elif rec.project_id:
                p_name_lower = (rec.project_id.name or '').strip().lower()
                if p_name_lower in ('other activities', 'other project activities'):
                    rec.l2_activity_name = 'Other'
                elif rec.task_id:
                    rec.l2_activity_name = f"{rec.project_id.name} / {rec.task_id.name}"
                else:
                    rec.l2_activity_name = rec.project_id.name
            else:
                rec.l2_activity_name = ''

    @api.constrains('name')
    def _check_description_word_count(self):
        """Enforce L3 description word limit (max 100 words)."""
        for rec in self:
            if rec.name:
                words = rec.name.strip().split()
                if len(words) > 100:
                    raise ValidationError(_("Task description (L3) cannot exceed 100 words (current: %d words).") % len(words))

    @api.constrains('timesheet_category_id', 'timesheet_activity_id')
    def _check_activity_category_match(self):
        """Ensure L2 activity belongs to selected L1 category."""
        for rec in self:
            if rec.timesheet_category_id and rec.timesheet_activity_id:
                if rec.timesheet_activity_id.category_id != rec.timesheet_category_id:
                    raise ValidationError(_("Selected Activity (L2) '%s' does not belong to Category (L1) '%s'.") % (
                        rec.timesheet_activity_id.name, rec.timesheet_category_id.name
                    ))

    # @api.constrains('date')
    # def _check_past_week_lock(self):
        # """Block standard employees from adding or modifying timesheets for past weeks."""
        # today = date.today()
        # offset = (today.weekday() + 1) % 7
        # current_week_start = today - timedelta(days=offset)

        # user = self.env.user
        # is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager')
        # is_hr = user.has_group('hr.group_hr_user') or user.has_group('hr.group_hr_manager')
        # current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

        # for rec in self:
        #     # Time off requests / holidays are managed via the Time Off app; skip past-week lock check
        #     if hasattr(rec, 'holiday_id') and rec.holiday_id:
        #         continue

        #     # Only enforce when there are hours logged on the line
        #     if not getattr(rec, 'unit_amount', 0):
        #         continue

        #     # Only enforce past-week lock for employees whose role_band is below the threshold.
        #     # Employees with role_band >= 8 are exempt from these restrictions.
        #     try:
        #         rb_val = int(rec.employee_id.role_band) if rec.employee_id and rec.employee_id.role_band else None
        #     except Exception:
        #         rb_val = None

        #     if rb_val is not None and rb_val >= ROLE_BAND_THRESHOLD:
        #         continue

        #     if rec.date and rec.date < current_week_start:
        #         raise UserError(_("Timesheets for previous weeks (before %s) cannot be created, modified, or submitted.") % current_week_start.strftime('%Y-%m-%d'))

    @api.onchange('employee_id')
    def _onchange_employee_id_filter_projects(self):
        """Filter project_id dropdown to only projects where employee is tagged in Employee Allocation or mapped in SSD Allocation.
        Always includes 'Other Activities' so anyone can select Other without allocation."""
        emp = self.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if emp and 'project.resource.allocation' in self.env:
            allocs = self.env['project.resource.allocation'].sudo().search([
                '|', ('employee_id', '=', emp.id), ('ssd_id', '=', emp.id)
            ])
            project_ids = set(allocs.mapped('project_id').ids)
            other_projs = self.env['project.project'].sudo().search([
                ('name', 'in', ['Other Activities', 'Other Project Activities', 'Other'])
            ])
            project_ids |= set(other_projs.ids)
            return {'domain': {'project_id': [('id', 'in', list(project_ids))]}}
        return {'domain': {'project_id': []}}

    @api.constrains('timesheet_category_id', 'lead_id', 'project_id', 'employee_id', 'timesheet_activity_id')
    def _check_category_l2_allocation(self):
        """Enforce salesperson mapping for Revenue Generation and project allocation/SSD mapping for Delivery / Project Execution.
        Completely bypassed for 'Other' option so anyone can fill without allocation."""
        for rec in self:
            # Bypass 'Other' option completely
            is_other = (
                (rec.project_id and (rec.project_id.name or '').strip().lower() in ('other activities', 'other project activities', 'other')) or
                (rec.timesheet_activity_id and (rec.timesheet_activity_id.name or '').strip().lower() == 'other') or
                ((rec.l2_activity_name or '').strip().lower() == 'other')
            )
            if is_other:
                continue
            if not rec.timesheet_category_id:
                if rec.project_id and 'project.resource.allocation' in self.env and self.env.user and not self.env.user.has_group('base.group_system'):
                    emp = rec.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
                    if emp:
                        has_alloc = self.env['project.resource.allocation'].sudo().search_count([
                            '|', ('employee_id', '=', emp.id), ('ssd_id', '=', emp.id),
                            ('project_id', '=', rec.project_id.id),
                        ])
                        if not has_alloc:
                            raise ValidationError(_("For timesheets, you can only select projects where you are mapped under project resource allocation or SSD mapping."))
                continue
            cat = rec.timesheet_category_id
            if (cat.is_crm or cat.code == 'revenue_generation') and rec.lead_id:
                if self.env.user and not self.env.user.has_group('base.group_system'):
                    if rec.lead_id.user_id != self.env.user:
                        raise ValidationError(_("For Revenue Generation, you can only select leads/opportunities where you are mapped as the salesperson."))
            elif (cat.is_project or cat.code == 'delivery_project') and rec.project_id:
                if 'project.resource.allocation' in self.env and self.env.user and not self.env.user.has_group('base.group_system'):
                    emp = rec.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
                    if emp:
                        has_alloc = self.env['project.resource.allocation'].sudo().search_count([
                            '|', ('employee_id', '=', emp.id), ('ssd_id', '=', emp.id),
                            ('project_id', '=', rec.project_id.id),
                        ])
                        if not has_alloc:
                            raise ValidationError(_("For Delivery / Project Execution, you can only select projects where you are mapped under project resource allocation or SSD mapping."))

    @api.constrains('project_id', 'employee_id', 'date', 'unit_amount', 'timesheet_activity_id')
    def _check_project_allocation_duration_and_hours(self):
        """
        Validate that timesheet entries for a project:
        1. Fall within the allocated start_date and end_date of the employee.
        2. Do not exceed the allocated hours (working days * 9) for that allocation window.
        Completely bypassed for 'Other' option so anyone can fill without allocation.
        """
        for rec in self:
            if not rec.project_id or not rec.employee_id or not rec.date or rec.unit_amount <= 0.0:
                continue
            # Bypass 'Other' option completely
            is_other = (
                (rec.project_id and (rec.project_id.name or '').strip().lower() in ('other activities', 'other project activities', 'other')) or
                (rec.timesheet_activity_id and (rec.timesheet_activity_id.name or '').strip().lower() == 'other') or
                ((rec.l2_activity_name or '').strip().lower() == 'other')
            )
            if is_other:
                continue
            if 'holiday_id' in self.env['account.analytic.line']._fields and rec.holiday_id:
                continue
            if 'project.resource.allocation' not in self.env:
                continue

            emp = rec.employee_id
            allocs = self.env['project.resource.allocation'].sudo().search([
                ('project_id', '=', rec.project_id.id),
                '|', ('employee_id', '=', emp.id), ('ssd_id', '=', emp.id),
            ])
            if not allocs:
                if self.env.user and not self.env.user.has_group('base.group_system'):
                    raise ValidationError(_(
                        "You can only fill timesheets for projects where you are allocated under Employee Allocation or SSD Mapping.\n"
                        "Employee '%s' has no resource allocation on project '%s'."
                    ) % (emp.name, rec.project_id.display_name or rec.project_id.name))
                continue

            # 1. Date Range Check: not allowed before start date or after end date
            matching_allocs = allocs.filtered(
                lambda a: a.start_date and a.end_date and a.start_date <= rec.date <= a.end_date
            )
            if not matching_allocs:
                date_ranges = ", ".join([
                    f"{a.start_date.strftime('%d-%b-%Y')} to {a.end_date.strftime('%d-%b-%Y')}"
                    for a in allocs if a.start_date and a.end_date
                ])
                raise ValidationError(_(
                    "You can only fill timesheets for project '%s' within your allocated duration (%s).\n"
                    "The system does not allow filling timesheets on %s (outside allocated start and end dates)."
                ) % (rec.project_id.display_name or rec.project_id.name, date_ranges, rec.date.strftime('%d-%b-%Y')))

            # 2. Total Allocated Hours Check for the matching allocation window
            min_start = min(matching_allocs.mapped('start_date'))
            max_end = max(matching_allocs.mapped('end_date'))
            total_allocated_hours = sum(
                (a.allocated_hours if a.allocated_hours else (a._get_working_days() * 9.0 if hasattr(a, '_get_working_days') else 0.0))
                for a in matching_allocs
            )
            if total_allocated_hours > 0:
                line_domain = [
                    ('project_id', '=', rec.project_id.id),
                    ('employee_id', '=', emp.id),
                    ('date', '>=', min_start),
                    ('date', '<=', max_end),
                ]
                if rec.id:
                    line_domain.append(('id', '!=', rec.id))
                if 'holiday_id' in self.env['account.analytic.line']._fields:
                    line_domain.append(('holiday_id', '=', False))

                existing_lines = self.env['account.analytic.line'].sudo().search(line_domain)
                existing_hours = sum(existing_lines.mapped('unit_amount'))
                if existing_hours + rec.unit_amount > total_allocated_hours + 0.001:
                    raise ValidationError(_(
                        "Total timesheet hours for project '%s' from %s to %s cannot exceed the allocated %.2f hours.\n"
                        "Already logged: %.2f hrs, Attempting to save: %.2f hrs (Total: %.2f hrs)."
                    ) % (
                        rec.project_id.display_name or rec.project_id.name,
                        min_start.strftime('%d-%b-%Y'),
                        max_end.strftime('%d-%b-%Y'),
                        total_allocated_hours,
                        existing_hours,
                        rec.unit_amount,
                        existing_hours + rec.unit_amount
                    ))

    @api.constrains("unit_amount", "employee_id", "date")
    def _check_max_hours_per_day(self):
        """
        Prevent employees from having more than 9 total timesheet hours on a single day.
        Time-off analytic lines are excluded.
        Employees with role_band >= 8 are excluded.
        """
        AnalyticLine = self.env["account.analytic.line"]
        for rec in self:
            if not rec.employee_id or not rec.date:
                continue
            if "holiday_id" in AnalyticLine._fields:
                if rec.holiday_id:
                    continue
            try:
                role_band = (
                    int(rec.employee_id.role_band)
                    if rec.employee_id.role_band
                    else None
                )
            except (TypeError, ValueError):
                role_band = None

            # Role band 8+ is exempt. Regular users (None or < 8) are checked.
            if role_band is not None and role_band >= ROLE_BAND_THRESHOLD:
                continue
            if rec.unit_amount <= 0:
                continue
            domain = [
                ("employee_id", "=", rec.employee_id.id),
                ("date", "=", rec.date),
            ]

            if "holiday_id" in AnalyticLine._fields:
                domain.append(("holiday_id", "=", False))

            day_lines = AnalyticLine.search(domain)

            total_hours = sum(
                day_lines.mapped("unit_amount")
            )

            # Maximum 9 hours per day
            if total_hours > 9.001:
                raise ValidationError(
                    _(
                        "You cannot log more than 9 hours for a single day "
                        "(%s).\n\n"
                        "Total logged hours: %.2f"
                    )
                    % (
                        rec.date.strftime("%Y-%m-%d"),
                        total_hours,
                    )
                )
            
    def _check_can_write(self, values):
        """
        Allow updating approval workflow fields (state, remarks) on timesheets linked
        to time off requests, while preserving Odoo's core check against modifying hours/project/dates.
        """
        allowed_fields = {'state', 'remarks'}
        if set(values.keys()).issubset(allowed_fields):
            return True
        if hasattr(super(), '_check_can_write'):
            return super()._check_can_write(values)
        return True

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('employee_id') and not vals.get('user_id'):
                emp = self.env['hr.employee'].browse(vals['employee_id'])
                vals['user_id'] = emp.user_id.id or self.env.uid
            elif not vals.get('user_id') and (vals.get('timesheet_category_id') or vals.get('timesheet_activity_id') or vals.get('project_id')):
                vals['user_id'] = self.env.uid
        return super().create(vals_list)

    def write(self, values):
        """
        Allow approval status and remarks updates on timesheet lines linked to Time Off requests (holiday_id)
        by using superuser mode when updating only approval fields.
        Also ensure user_id is kept consistent with employee_id.
        """
        if values.get('employee_id') and not values.get('user_id'):
            emp = self.env['hr.employee'].browse(values['employee_id'])
            if emp.user_id:
                values['user_id'] = emp.user_id.id
        allowed_fields = {'state', 'remarks'}
        if set(values.keys()).issubset(allowed_fields) and any(getattr(line, 'holiday_id', False) for line in self):
            return super(AccountAnalyticLine, self.sudo()).write(values)
        return super().write(values)

    def init(self):
        super().init()
        # Backfill user_id and is_timesheet for existing lines where user_id was NULL or is_timesheet was FALSE
        self.env.cr.execute("""
            UPDATE account_analytic_line aal
            SET user_id = he.user_id
            FROM hr_employee he
            WHERE aal.employee_id = he.id
              AND aal.user_id IS NULL
              AND he.user_id IS NOT NULL;

            UPDATE account_analytic_line
            SET is_timesheet = TRUE
            WHERE (project_id IS NOT NULL OR timesheet_category_id IS NOT NULL OR timesheet_activity_id IS NOT NULL OR employee_id IS NOT NULL)
              AND (is_timesheet IS FALSE OR is_timesheet IS NULL);
        """)
        # Dynamically update standard hr_timesheet record rules if present to remove project_id != False
        rules = self.env['ir.rule'].sudo().search([
            ('model_id.model', '=', 'account.analytic.line'),
            ('name', 'in', [
                'account.analytic.line.timesheet.user',
                'account.analytic.line.timesheet.approver',
                'account.analytic.line.timesheet.manager',
            ])
        ])
        for r in rules:
            if r.name == 'account.analytic.line.timesheet.user':
                r.domain_force = "['|', ('user_id', '=', user.id), ('employee_id.user_id', '=', user.id)]"
            elif r.name == 'account.analytic.line.timesheet.approver':
                r.domain_force = "['|', '|', ('user_id', '=', user.id), ('employee_id.user_id', '=', user.id), ('employee_id.parent_id.user_id', '=', user.id)]"
            elif r.name == 'account.analytic.line.timesheet.manager':
                r.domain_force = "[(1, '=', 1)]"

    def action_submit(self):
        today = date.today()
        offset = (today.weekday() + 1) % 7
        current_week_start = today - timedelta(days=offset)

        user = self.env.user
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_hr = user.has_group('hr.group_hr_user') or user.has_group('hr.group_hr_manager') or user.has_group('hr_timesheet.group_hr_timesheet_approver')
        current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

        submitted_recs = self.filtered(lambda r: r.state == 'draft' and not (hasattr(r, 'holiday_id') and r.holiday_id))
        for rec in self:
            # Bypass timesheets linked to time off requests completely
            if hasattr(rec, 'holiday_id') and rec.holiday_id:
                continue

            if rec.date and rec.date < current_week_start:
                # Only enforce past-week submission restriction for employees with role_band < 8.
                try:
                    rb_val = int(rec.employee_id.role_band) if rec.employee_id and rec.employee_id.role_band else None
                except Exception:
                    rb_val = None

                # if rb_val is not None and rb_val < ROLE_BAND_THRESHOLD:
                #     is_manager = current_employee and rec.employee_id.parent_id.id == current_employee.id
                #     if not (is_admin or is_hr or is_manager):
                #         raise UserError(_("Timesheets for previous weeks cannot be submitted for approval."))

            # Allow N timesheets for the day, but verify daily sum does not exceed 9.0 hours
            if rec.state == 'draft':
                try:
                    rb_val = int(rec.employee_id.role_band) if rec.employee_id and rec.employee_id.role_band else None
                except Exception:
                    rb_val = None

                if rb_val is None or rb_val < ROLE_BAND_THRESHOLD:
                    domain = [
                        ('employee_id', '=', rec.employee_id.id),
                        ('date', '=', rec.date),
                    ]
                    if 'holiday_id' in self.env['account.analytic.line']._fields:
                        domain.append(('holiday_id', '=', False))
                    day_lines = self.env['account.analytic.line'].sudo().search(domain)
                    total_hours = sum(day_lines.mapped('unit_amount'))
                    if total_hours > 9.001:
                        raise UserError(_(
                            "Total timesheet hours for %s on %s cannot exceed 9 hours (current total: %.2f hrs)."
                        ) % (rec.employee_id.name, rec.date.strftime('%Y-%m-%d'), total_hours))

                rec.sudo().write({'state': 'submitted'})
        return True

    def action_approve(self):
        user = self.env.user
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_hr_manager = user.has_group('hr.group_hr_manager')

        approved_recs = self.env['account.analytic.line']
        for rec in self:
            # Bypass timesheets linked to time off requests completely
            if hasattr(rec, 'holiday_id') and rec.holiday_id:
                continue

            current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

            # Block self-approval for non-admins
            if current_employee and rec.employee_id.id == current_employee.id and not is_admin:
                raise UserError(_("You are not authorized to approve your own timesheet. Only your reporting manager can approve or refuse your timesheet."))

            is_manager = (current_employee and rec.employee_id.parent_id.id == current_employee.id) or is_hr_manager or is_admin

            if not is_manager:
                raise UserError(_("You are not authorized for the approval of timesheets for %s. Only their reporting manager can approve or refuse them.") % rec.employee_id.name)

            if rec.state == 'submitted':
                rec.sudo().write({'state': 'approved'})
                approved_recs |= rec

        if approved_recs:
            dashboard_model = self.env['bxi.timesheet.dashboard']
            current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
            approver_name = current_employee.name if current_employee else user.name
            for emp in approved_recs.mapped('employee_id'):
                emp_lines = approved_recs.filtered(lambda l: l.employee_id == emp)
                total_hours = sum(emp_lines.mapped('unit_amount'))
                dates = emp_lines.mapped('date')
                min_date = min(dates) if dates else date.today()
                max_date = max(dates) if dates else date.today()
                period_str = f"{min_date.strftime('%d %b %Y')} to {max_date.strftime('%d %b %Y')}" if min_date != max_date else min_date.strftime('%d %b %Y')
                dashboard_model._send_timesheet_email_notification(emp, period_str, round(total_hours, 2), 'approve', approver_name=approver_name)

        return True

    def action_refuse(self):
        user = self.env.user
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_hr_manager = user.has_group('hr.group_hr_manager')

        refused_recs = self.env['account.analytic.line']
        for rec in self:
            # Bypass timesheets linked to time off requests completely
            if hasattr(rec, 'holiday_id') and rec.holiday_id:
                continue

            current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

            # Block self-refusal for non-admins
            if current_employee and rec.employee_id.id == current_employee.id and not is_admin:
                raise UserError(_("You are not authorized to refuse your own timesheet. Only your reporting manager can approve or refuse your timesheet."))

            is_manager = (current_employee and rec.employee_id.parent_id.id == current_employee.id) or is_hr_manager or is_admin

            if not is_manager:
                raise UserError(_("You are not authorized for the refusal of timesheets for %s. Only their reporting manager can approve or refuse them.") % rec.employee_id.name)

            if rec.state == 'submitted':
                rec.sudo().write({'state': 'refused'})
                refused_recs |= rec

        if refused_recs:
            dashboard_model = self.env['bxi.timesheet.dashboard']
            current_employee = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
            approver_name = current_employee.name if current_employee else user.name
            for emp in refused_recs.mapped('employee_id'):
                emp_lines = refused_recs.filtered(lambda l: l.employee_id == emp)
                total_hours = sum(emp_lines.mapped('unit_amount'))
                dates = emp_lines.mapped('date')
                min_date = min(dates) if dates else date.today()
                max_date = max(dates) if dates else date.today()
                period_str = f"{min_date.strftime('%d %b %Y')} to {max_date.strftime('%d %b %Y')}" if min_date != max_date else min_date.strftime('%d %b %Y')
                dashboard_model._send_timesheet_email_notification(emp, period_str, round(total_hours, 2), 'refuse', approver_name=approver_name)

        return True

    @api.model
    def _cron_check_unpaid_leaves(self):
        """
        Daily check for employees who have not logged timesheets
        for 6 consecutive working days.
        If all previous 6 working days have no timesheet and no
        approved leave, create a 1-day LWP for today and validate it
        automatically.
        """
        import logging
        _logger = logging.getLogger(__name__)
        today = fields.Date.today()

        # Do not create automatic LWP on Saturday/Sunday
        if today.weekday() >= 5:
            _logger.info(
                "BXI Timesheet Cron: Weekend detected (%s), "
                "skipping auto LWP creation.",
                today.strftime('%A')
            )
            return True

        # ---------------------------------------------------------
        # Get previous 6 working days
        # Monday = 0 ... Friday = 4
        # Saturday/Sunday are excluded
        # ---------------------------------------------------------
        working_days = []
        check_date = today - timedelta(days=1)
        while len(working_days) < 6:
            if check_date.weekday() < 5:  # Monday-Friday
                working_days.append(check_date)

            check_date -= timedelta(days=1)

        # Optional: sort oldest -> newest
        working_days.sort()

        _logger.info(
            "BXI Timesheet Cron: Checking previous 6 working days: %s",
            working_days
        )

        # ---------------------------------------------------------
        # Get active employees
        # ---------------------------------------------------------
        employees = self.env['hr.employee'].sudo().search([
            ('active', '=', True)
        ])

        for emp in employees:
            try:
                doj = emp.emp_date_of_joining
                if not doj:
                    _logger.warning(
                        "Employee %s has no Date of Joining. Skipping LWP check.",
                        emp.name
                    )
                    continue
                if doj >= today:
                    _logger.info(
                        "Employee %s joined on %s. Skipping LWP check.",
                        emp.name,
                        doj
                    )
                    continue
                employee_working_days = [
                    day for day in working_days if day >= doj
                ]

                if len(employee_working_days) < 6:
                    _logger.info(
                        "Employee %s has only %s eligible working days after DOJ %s. Skipping LWP check.",
                        emp.name,
                        len(employee_working_days),
                        doj
                    )
                    continue

                try:
                    emp_rb = int(emp.role_band) if emp.role_band else None
                except (TypeError, ValueError):
                    emp_rb = None

                if emp_rb is not None and emp_rb >= ROLE_BAND_THRESHOLD:
                    continue

                # -------------------------------------------------
                # Find LWP Leave Type
                # Company-specific first, then global
                # -------------------------------------------------
                unpaid_type = self.env['hr.leave.type'].sudo().search([
                    ('company_id', '=', emp.company_id.id),
                    ('code', '=', 'LWP'),
                ], limit=1)

                if not unpaid_type:
                    unpaid_type = self.env['hr.leave.type'].sudo().search([
                        ('company_id', '=', False),
                        ('code', '=', 'LWP'),
                    ], limit=1)

                if not unpaid_type:
                    _logger.warning(
                        "LWP leave type (code='LWP') not found for employee %s "
                        "(company: %s).",
                        emp.name,
                        emp.company_id.name,
                    )
                    continue

                # -------------------------------------------------
                # Find timesheets for previous 6 working days
                # -------------------------------------------------
                logged_days = self.env['account.analytic.line'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('date', 'in', employee_working_days),
                    ('unit_amount', '>', 0.0),
                ])

                # Dates on which employee has timesheet
                distinct_logged_dates = set(
                    logged_days.mapped('date')
                )

                # -------------------------------------------------
                # Find approved/validated leaves
                #
                # Approved leave counts as attendance/presence
                # for that working day and therefore should NOT
                # trigger automatic LWP.
                # -------------------------------------------------
                approved_leaves = self.env['hr.leave'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('request_date_from', '<=', max(employee_working_days)),
                    ('request_date_to', '>=', min(employee_working_days)),
                    ('state', '=', 'validate'),
                ])

                for leave in approved_leaves:

                    start_date = leave.request_date_from
                    end_date = leave.request_date_to

                    current_date = start_date

                    while current_date <= end_date:

                        if current_date in employee_working_days:
                            distinct_logged_dates.add(current_date)

                        current_date += timedelta(days=1)

                # -------------------------------------------------
                # Calculate missing working days
                # -------------------------------------------------
                missing_days = [
                    day
                    for day in employee_working_days
                    if day not in distinct_logged_dates
                ]

                _logger.info(
                    "Employee: %s | Working Days: %s | "
                    "Missing Days: %s",
                    emp.name,
                    employee_working_days,
                    missing_days,
                )

                # -------------------------------------------------
                # IMPORTANT:
                # LWP should be created ONLY when ALL 6 previous
                # working days are missing.
                # -------------------------------------------------
                if len(missing_days) != 6:
                    continue

                # -------------------------------------------------
                # Check whether LWP already exists for TODAY
                # -------------------------------------------------
                existing_leave = self.env['hr.leave'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('holiday_status_id', '=', unpaid_type.id),
                    ('request_date_from', '=', today),
                    ('request_date_to', '=', today),
                    ('state', 'not in', ('cancel', 'refuse')),
                ], limit=1)

                if existing_leave:
                    _logger.info(
                        "LWP already exists for employee %s on %s. "
                        "Skipping duplicate.",
                        emp.name,
                        today,
                    )
                    continue

                # -------------------------------------------------
                # Create LWP
                # -------------------------------------------------
                leave = self.env['hr.leave'].sudo().with_context(
                    allowed_company_ids=[emp.company_id.id]
                ).create({
                    'employee_id': emp.id,
                    'holiday_status_id': unpaid_type.id,
                    'request_date_from': today,
                    'request_date_to': today,
                    'number_of_days': 1.0,
                    'company_id': emp.company_id.id,
                    'name': (
                        'Auto-created: Leave Without Pay '
                        '(No timesheet logged for 6 consecutive working days)'
                    ),
                })

                # -------------------------------------------------
                # Directly validate / approve LWP
                # -------------------------------------------------
                if leave.state != 'validate':
                    leave.sudo().action_validate()

                # -------------------------------------------------
                # Verify final state
                # -------------------------------------------------
                if leave.state == 'validate':
                    _logger.info(
                        "BXI Timesheet Cron: LWP successfully "
                        "created and validated for employee %s "
                        "on %s. Leave ID: %s",
                        emp.name,
                        today,
                        leave.id,
                    )
                else:
                    _logger.error(
                        "BXI Timesheet Cron: LWP created for employee %s "
                        "but could not be validated. Current state: %s, "
                        "Leave ID: %s",
                        emp.name,
                        leave.state,
                        leave.id,
                    )

            except Exception:
                _logger.exception(
                    "BXI Timesheet Cron: Failed to process automatic "
                    "LWP for employee %s",
                    emp.name,
                )

        return True

    @api.model
    def _cron_send_consolidated_approval_emails(self):
        """
        Daily scheduled action to send consolidated email notifications to reporting managers
        containing all submitted timesheets pending approval for their direct reports.
        """
        import logging
        _logger = logging.getLogger(__name__)

        submitted_lines = self.sudo().search([('state', '=', 'submitted')])
        if not submitted_lines:
            _logger.info("BXI Timesheet Cron: No submitted timesheets pending approval.")
            return True

        # Group lines by employee
        employee_data = {}
        for emp in submitted_lines.mapped('employee_id'):
            emp_lines = submitted_lines.filtered(lambda l: l.employee_id == emp)
            total_hours = sum(emp_lines.mapped('unit_amount'))
            dates = emp_lines.mapped('date')
            today_date = fields.Date.today()
            min_date = min(dates) if dates else today_date
            max_date = max(dates) if dates else today_date
            period_str = f"{min_date.strftime('%d %b %Y')} to {max_date.strftime('%d %b %Y')}" if min_date != max_date else min_date.strftime('%d %b %Y')

            employee_data[emp] = {
                'total_hours': round(total_hours, 2),
                'period_str': period_str,
                'department': emp.department_id.name or 'N/A',
            }

        # Group employees by manager
        manager_employees = {}
        for emp in employee_data.keys():
            manager = emp.parent_id
            if manager not in manager_employees:
                manager_employees[manager] = []
            manager_employees[manager].append(emp)

        # For each manager, compose and send a single consolidated email
        for manager, emp_list in manager_employees.items():
            company = manager.company_id if manager and manager.company_id else self.env.company
            manager_name = manager.name if manager else 'Manager'
            manager_email = (manager.work_email or (manager.user_id and manager.user_id.email)) if manager else False

            if not manager_email:
                _logger.warning(
                    f"BXI Timesheet Cron: Direct manager {manager_name} has no configured email. Skipping consolidated notification for their team."
                )
                continue

            # Build HTML table rows for all employees under this manager
            rows_html = ""
            for idx, emp in enumerate(emp_list):
                info = employee_data[emp]
                bg_style = "background: #f8fafc;" if idx % 2 == 0 else ""
                rows_html += f"""
                <tr style="{bg_style}">
                    <td style="padding: 10px 14px; border: 1px solid #cbd5e1; font-weight: bold;">{emp.name}</td>
                    <td style="padding: 10px 14px; border: 1px solid #cbd5e1;">{info['department']}</td>
                    <td style="padding: 10px 14px; border: 1px solid #cbd5e1;">{info['period_str']}</td>
                    <td style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: right;"><strong style="color: #4f46e5;">{info['total_hours']} hrs</strong></td>
                </tr>
                """

            subject = f"[Timesheet Approval Required] Consolidated Submissions Summary ({fields.Date.today().strftime('%d %b %Y')})"
            body_html = f"""
                <div style="font-family: 'Segoe UI', Helvetica, Arial, sans-serif; padding: 25px; color: #1e293b; max-width: 650px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
                    <h2 style="color: #4f46e5; margin-top: 0; font-size: 20px;">Timesheet Submissions Pending Approval</h2>
                    <p style="font-size: 14px; line-height: 1.6;">Dear <strong>{manager_name}</strong>,</p>
                    <p style="font-size: 14px; line-height: 1.6;">The following employees under your supervision have submitted their timesheets for approval. Please review the summary below:</p>
                    
                    <table style="width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 13px;">
                        <thead>
                            <tr style="background: #4f46e5; color: #ffffff;">
                                <th style="padding: 10px 14px; border: 1px solid #4f46e5; text-align: left;">Employee Name</th>
                                <th style="padding: 10px 14px; border: 1px solid #4f46e5; text-align: left;">Department</th>
                                <th style="padding: 10px 14px; border: 1px solid #4f46e5; text-align: left;">Period</th>
                                <th style="padding: 10px 14px; border: 1px solid #4f46e5; text-align: right;">Total Hours</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows_html}
                        </tbody>
                    </table>

                    <p style="font-size: 14px; line-height: 1.6;">Kindly log in to your Odoo Timesheet Dashboard to review and approve these submissions.</p>
                    <hr style="border: none; border-top: 1px solid #e2e8f0; margin-top: 25px;"/>
                    <p style="font-size: 12px; color: #64748b; margin-bottom: 0;">This is an automated consolidated notification from {company.name} Timesheet System.</p>
                </div>
            """

            try:
                self.env['mail.mail'].sudo().create({
                    'subject': subject,
                    'body_html': body_html,
                    'email_to': manager_email,
                    'email_from': 'hrsupport@bxitech.com',
                }).send()
                _logger.info("BXI Timesheet Cron: Sent consolidated timesheet approval email to %s for %d employees", manager_email, len(emp_list))
            except Exception as e:
                _logger.error("BXI Timesheet Cron: Failed to send consolidated email to %s: %s", manager_email, str(e))

        return True
   
    @api.model
    def _cron_send_monthly_timesheet_compliance_email(self):
        """
        Runs on the 21st of each month.
        Checks the current month from the 1st up to yesterday (the 20th)
        for missing timesheets and attendance. Dates before joining,
        public holidays and approved leave are excluded.
        This cron only sends notifications; it does not create LWP.
        """
        import logging
        import html
        import calendar
        import pytz
        from datetime import date, timedelta

        _logger = logging.getLogger(__name__)

        today = fields.Date.today()

        # Audit the current month up to yesterday; today is still in progress.
        period_start = today.replace(day=1)
        period_end = today - timedelta(days=1)

        # Prevent execution on any date other than the 21st.
        # This also protects against someone running the cron manually.
        if today.day != 21:
            _logger.info(
                "Monthly compliance email skipped: today is %s, not the 21st.",
                today,
            )
            return True

        # Monday-Friday, following the existing timesheet cron.
        working_days = []
        current_date = period_start

        while current_date <= period_end:
            if current_date.weekday() < 5:
                working_days.append(current_date)
            current_date += timedelta(days=1)

        Employee = self.env["hr.employee"].sudo()
        Timesheet = self.env["account.analytic.line"].sudo()
        Attendance = self.env["hr.attendance"].sudo()
        Leave = self.env["hr.leave"].sudo()
        Mail = self.env["mail.mail"].sudo()

        employees = Employee.search([("active", "=", True)])

        # Public holidays are not checked, same as on the timesheet dashboard.
        holiday_dates = self.env[
            "bxi.timesheet.dashboard"
        ]._get_public_holiday_dates(
            employees, period_start, period_end,
            pytz.timezone("Asia/Kolkata"),
        )

        period_label = period_start.strftime("%B %Y")
        emails_sent = 0
        employees_with_issues = 0

        for employee in employees:
            # Preserve the role-band exclusion in the existing cron.
            try:
                role_band = (
                    int(employee.role_band)
                    if employee.role_band
                    else None
                )
            except (TypeError, ValueError):
                role_band = None

            if role_band is not None and role_band >= ROLE_BAND_THRESHOLD:
                continue

            # Dates before the employee's date of joining are not checked.
            joining_date = (
                "emp_date_of_joining" in employee._fields
                and employee.emp_date_of_joining
            )
            employee_working_days = [
                day for day in working_days
                if not joining_date or day >= joining_date
            ]
            if not employee_working_days:
                continue

            email = (
                employee.work_email
                or employee.user_id.email
                or employee.work_contact_id.email
                if hasattr(employee, "work_contact_id")
                else employee.work_email or employee.user_id.email
            )

            if not email:
                _logger.warning(
                    "Monthly compliance email skipped for employee %s: "
                    "no work email configured.",
                    employee.display_name,
                )
                continue

            # Get approved leaves overlapping the month. Leave still
            # awaiting approval is checked like any other day.
            approved_leaves = Leave.search([
                ("employee_id", "=", employee.id),
                ("state", "=", "validate"),
                ("request_date_from", "<=", period_end),
                ("request_date_to", ">=", period_start),
            ])

            approved_leave_dates = set()
            for leave in approved_leaves:
                leave_start = leave.request_date_from or period_start
                leave_end = leave.request_date_to or period_end

                day = max(leave_start, period_start)
                last_day = min(leave_end, period_end)

                while day <= last_day:
                    approved_leave_dates.add(day)
                    day += timedelta(days=1)

            excluded_dates = holiday_dates[employee.id] | approved_leave_dates

            # Load timesheets for the employee and audited month.
            timesheets = Timesheet.search([
                ("employee_id", "=", employee.id),
                ("date", ">=", period_start),
                ("date", "<=", period_end),
                ("unit_amount", ">", 0),
            ])
            timesheet_dates = set(timesheets.mapped("date"))

            # Load attendance records in the audited month.
            # check_in is a UTC datetime in Odoo.
            # This uses UTC calendar-day boundaries; if your employees
            # work across time zones, adapt these boundaries to each
            # employee's local timezone.
            month_start_dt = fields.Datetime.to_datetime(period_start)
            month_end_dt = fields.Datetime.to_datetime(
                period_end + timedelta(days=1)
            )

            attendances = Attendance.search([
                ("employee_id", "=", employee.id),
                ("check_in", ">=", month_start_dt),
                ("check_in", "<", month_end_dt),
            ])

            attendance_by_date = {}
            for attendance in attendances:
                attendance_day = fields.Datetime.to_datetime(
                    attendance.check_in
                ).date()
                attendance_by_date.setdefault(attendance_day, []).append(
                    attendance
                )

            issues = []

            for work_date in employee_working_days:
                # Public holiday or approved leave means this date is not checked.
                if work_date in excluded_dates:
                    continue

                missing = []

                # Check timesheet submission for the date.
                if work_date not in timesheet_dates:
                    missing.append("Missing timesheet")

                # Check attendance and check-out.
                day_attendances = attendance_by_date.get(work_date, [])

                if not day_attendances:
                    missing.append("Missing attendance check-in/check-out")
                else:
                    # Any open attendance record indicates a missing checkout.
                    open_attendance = any(
                        not attendance.check_out
                        for attendance in day_attendances
                    )

                    if open_attendance:
                        missing.append("Missing attendance check-out")

                if missing:
                    issues.append({
                        "date": work_date.strftime("%d-%m-%Y"),
                        "items": ", ".join(missing),
                    })

            if not issues:
                continue

            employees_with_issues += 1

            # Build a safe HTML list of dates and issues.
            issue_rows = "".join(
                "<tr>"
                "<td style='padding:8px;border:1px solid #ddd;'>%s</td>"
                "<td style='padding:8px;border:1px solid #ddd;'>%s</td>"
                "</tr>"
                % (
                    html.escape(item["date"]),
                    html.escape(item["items"]),
                )
                for item in issues
            )

            employee_name = html.escape(employee.name or "Employee")
            subject = (
                "Auto LWP for Non-Compliance in Timesheet Management System and Attendance Records"
            )

            body_html = """
                <div>
                    <p>Dear %s,</p>

                    <p>
                        Our records show that your timesheet and/or
                        attendance records were incomplete for the dates
                        listed below during <strong>%s</strong>.
                    </p>

                    <table style="border-collapse:collapse;width:100%%;">
                        <thead>
                            <tr>
                                <th style="padding:8px;border:1px solid #ddd;">
                                    Date
                                </th>
                                <th style="padding:8px;border:1px solid #ddd;">
                                    Missing Record
                                </th>
                            </tr>
                        </thead>
                        <tbody>%s</tbody>
                    </table>

                    <p>
                        Please apply for leave regularization for the
                        affected date(s) if you were unable to complete
                        your timesheet or attendance records for a genuine
                        reason. If no regularization request is submitted,
                        the applicable day may remain recorded as LWP
                        according to company policy.
                    </p>

                    <p><strong>Terms:</strong></p>
                    <ol>
                        <li>
                            Reversal of auto-LWP can be requested up to
                            the 21st of each month.
                        </li>
                        <li>
                            Reversals for LWP applied on or before the
                            21st can be processed by RM and completed in
                            the following month's payroll cycle.
                        </li>
                        <li>
                            LWP regularization is available for one year
                            only, and only for employees who have completed
                            one year in the company.
                        </li>
                        <li>
                            Reversals are processed on the 25th of each
                            month. These terms are managed by the System
                            Administrator.
                        </li>
                    </ol>

                    <p>
                        Regards,<br/>
                        HR Team
                    </p>
                </div>
            """ % (
                employee_name,
                html.escape(period_label),
                issue_rows,
            )
            try:
                sender_email = "hrsupport@bxitech.com"
                manager_email = (
                    employee.parent_id.work_email
                    or employee.parent_id.user_id.email
                    if employee.parent_id
                    else False
                )
                recipient_emails = {
                    email.strip()
                    for email in [
                        employee.work_email or employee.user_id.email,
                        manager_email,
                        sender_email,
                    ]
                    if email and email.strip()
                }
                mail = Mail.create({
                    "subject": subject,
                    "body_html": body_html,
                    "email_from": sender_email,
                    "email_to": ",".join(sorted(recipient_emails)),
                    "auto_delete": False,
                })
                mail.send()
                emails_sent += 1
                _logger.info(
                    "Monthly compliance email sent for employee %s. "
                    "Recipients: %s",
                    employee.display_name,
                    ", ".join(sorted(recipient_emails)),
                )
            except Exception:
                _logger.exception(
                    "Failed to send monthly compliance email to employee %s.",
                    employee.display_name,
                )
        _logger.info(
            "Monthly compliance cron finished for %s. "
            "Employees with issues: %s. Emails sent: %s.",
            period_label,
            employees_with_issues,
            emails_sent,
        )
        return True
