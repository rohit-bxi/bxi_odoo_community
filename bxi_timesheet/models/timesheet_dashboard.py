# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from datetime import datetime, timedelta, date
from odoo.exceptions import UserError
import logging
import pytz

_logger = logging.getLogger(__name__)
ROLE_BAND_THRESHOLD = 8


class BxiTimesheetDashboard(models.AbstractModel):
    """
    Transient/helper model to serve data for the Weekly Timesheet Dashboard.
    Requires no DB table.
    """
    _name = 'bxi.timesheet.dashboard'
    _description = 'Weekly Timesheet Dashboard API'

    @api.model
    def _get_or_create_other_project(self, company_id=None):
        """Helper to get or create the default 'Other Activities' project and task.
        Used whenever 'Other' is selected for any category.
        Both project and task are named 'Other Activities'.
        """
        Project = self.env['project.project'].sudo()
        Task = self.env['project.task'].sudo()

        # 1. Search for project named 'Other Activities' (case-insensitive)
        domain = [('name', '=ilike', 'Other Activities')]
        if company_id:
            domain = ['|', ('company_id', '=', False), ('company_id', '=', company_id)] + domain
        proj = Project.search(domain, limit=1)

        # Fallback without company filter or to legacy name
        if not proj:
            proj = Project.search([('name', '=ilike', 'Other Activities')], limit=1)
        if not proj:
            proj = Project.search([('name', '=ilike', 'Other Project Activities')], limit=1)
            if proj:
                proj.write({'name': 'Other Activities'})

        if not proj:
            vals = {
                'name': 'Other Activities',
                'allow_timesheets': True,
                'company_id': company_id or self.env.company.id,
            }
            proj = Project.create(vals)
        elif not proj.allow_timesheets:
            proj.write({'allow_timesheets': True})

        # 2. Search for task named 'Other Activities' under this project
        task = Task.search([
            ('project_id', '=', proj.id),
            ('name', '=ilike', 'Other Activities')
        ], limit=1)
        if not task:
            task = Task.search([
                ('project_id', '=', proj.id),
                ('name', '=ilike', 'Other Project Activities')
            ], limit=1)
            if task:
                task.write({'name': 'Other Activities'})

        if not task:
            task = Task.create({
                'name': 'Other Activities',
                'project_id': proj.id,
                'company_id': proj.company_id.id if proj.company_id else False,
            })
        return proj, task

    @api.model
    def get_dashboard_data(self, employee_id=None, start_date_str=None, filter_type='own'):
        """
        Fetch weekly timesheet records, projects, tasks, checkin/checkout times,
        and team list/summary. Returns structured dict for OWL dashboard.
        """
        user = self.env.user

        # Multi-company: IDs of all companies the current user is allowed to access
        allowed_company_ids = self.env.companies.ids

        # 1. Resolve employee and permissions using sudo (since normal users lack HR view access)
        current_employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
        ], limit=1)
        if not current_employee and user.email:
            current_employee = self.env['hr.employee'].sudo().search([
                ('work_email', '=', user.email),
            ], limit=1)

        # Timesheet specific permission resolution:
        # Determine admin and approver status strictly by Timesheet security groups & System Admin
        is_timesheet_admin = (
            user.has_group('base.group_system') or
            user.has_group('base.group_erp_manager') or
            user.has_group('hr_timesheet.group_timesheet_manager')
        )
        is_timesheet_approver = user.has_group('hr_timesheet.group_hr_timesheet_approver')

        # Subordinates check
        subordinates = self.env['hr.employee']
        if current_employee:
            subordinates = self.env['hr.employee'].sudo().search([
                ('parent_id', '=', current_employee.id),
            ])

        # If user has "User: own timesheets only" (and NOT Timesheet Admin/Approver):
        # They MUST only see themselves — hide team toggle and dropdown for other employees!
        has_own_timesheets_only = (
            user.has_group('hr_timesheet.group_hr_timesheet_user') and
            not is_timesheet_approver and
            not is_timesheet_admin
        )

        if has_own_timesheets_only:
            is_admin = False
            is_hr = False
            is_manager = False
            allowed_employees = current_employee if current_employee else self.env['hr.employee']
        elif is_timesheet_admin:
            is_admin = True
            is_hr = True
            is_manager = True
            allowed_employees = self.env['hr.employee'].sudo().search([
                ('active', '=', True),
            ])
        elif is_timesheet_approver or len(subordinates) > 0:
            is_admin = False
            is_hr = False
            is_manager = True
            allowed_employees = current_employee + subordinates if current_employee else subordinates
        elif current_employee:
            is_admin = False
            is_hr = False
            is_manager = False
            allowed_employees = current_employee
        else:
            is_admin = False
            is_hr = False
            is_manager = False
            allowed_employees = self.env['hr.employee']

        # Determine target employee
        target_employee = current_employee
        if employee_id:
            emp = self.env['hr.employee'].sudo().browse(int(employee_id))
            if emp in allowed_employees:
                target_employee = emp
            else:
                target_employee = current_employee

        # 2. Setup weekly date range
        current_week_start = self._get_current_week_start()
        if start_date_str:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            except ValueError:
                start_date = current_week_start
        else:
            start_date = current_week_start

        end_date = start_date + timedelta(days=6)
        # is_past_week = start_date < current_week_start (temporarily disabled per user request)
        is_past_week = False

        # 3. Retrieve projects and tasks (using sudo with company_id = False or company_id in allowed_company_ids)
        project_domain = [
            '|', ('company_id', '=', False), ('company_id', 'in', allowed_company_ids)
        ]

        # Filter projects: only those where employee is tagged in Employee Allocation or mapped in SSD Allocation
        # (Always include 'Other Activities' so anyone can fill for Other without allocation)
        if target_employee:
            allocated_project_ids = []
            if 'project.resource.allocation' in self.env:
                allocations = self.env['project.resource.allocation'].sudo().search([
                    '|', ('employee_id', '=', target_employee.id), ('ssd_id', '=', target_employee.id)
                ])
                allocated_project_ids = allocations.mapped('project_id').ids

            other_projects = self.env['project.project'].sudo().search([
                ('name', 'in', ['Other Activities', 'Other Project Activities', 'Other']),
                '|', ('company_id', '=', False), ('company_id', 'in', allowed_company_ids)
            ])
            all_proj_ids = set(allocated_project_ids) | set(other_projects.ids)
            project_domain.append(('id', 'in', list(all_proj_ids)))
        else:
            project_domain.append(('id', 'in', []))

        project_records = self.env['project.project'].sudo().search(project_domain)
        _logger.info(f"BXI Timesheet: Found {len(project_records)} projects for dashboard")
        projects = []
        for p in project_records:
            p_name = p.display_name or p.name or f"Project #{p.id}"
            projects.append({
                'id': p.id,
                'name': p.name or p_name,
                'display_name': p_name,
            })

        if 'company_id' in self.env['project.task']._fields:
            task_domain = [
                '|', ('company_id', '=', False), ('company_id', 'in', allowed_company_ids)
            ]
        else:
            task_domain = [
                '|', ('project_id', '=', False), '|', ('project_id.company_id', '=', False), ('project_id.company_id', 'in', allowed_company_ids)
            ]
        if target_employee:
            task_domain.append(('project_id', 'in', project_records.ids))

        task_records = self.env['project.task'].sudo().search(task_domain)
        _logger.info(f"BXI Timesheet: Found {len(task_records)} tasks for dashboard")
        tasks = []
        for t in task_records:
            t_name = t.display_name or t.name or f"Task #{t.id}"
            tasks.append({
                'id': t.id,
                'name': t.name or t_name,
                'display_name': t_name,
                'project_id': [t.project_id.id, t.project_id.display_name or t.project_id.name] if t.project_id else False,
            })

        # 3b. Fetch L1 Categories and their active L2 Activities
        # Only include categories linked to the logged-in user's employee department
        dept_id = current_employee.department_id.id if current_employee and current_employee.department_id else False
        if dept_id:
            dept_links = self.env['timesheet.department.category'].sudo().search([
                ('department_id', '=', dept_id),
                ('active', '=', True),
                ('category_id.active', '=', True),
            ])
            linked_cat_ids = dept_links.mapped('category_id').ids
            cat_records = self.env['timesheet.category'].sudo().search([
                ('id', 'in', linked_cat_ids),
                ('active', '=', True),
            ], order='sequence, id')
        else:
            cat_records = self.env['timesheet.category']
        categories_data = []
        for cat in cat_records:
            activities = []
            for act in cat.activity_ids.filtered(lambda a: a.active):
                activities.append({
                    'id': act.id,
                    'name': act.name,
                    'is_other': act.name.lower() == 'other',
                })
            if not any(a.get('is_other') for a in activities):
                activities.append({
                    'id': 'other',
                    'name': 'Other',
                    'is_other': True,
                })
            categories_data.append({
                'id': cat.id,
                'name': cat.name,
                'code': cat.code or '',
                'is_crm': cat.is_crm,
                'is_project': cat.is_project,
                'activities': activities,
            })

        # 3c. Fetch Own CRM Leads / Opportunities for Revenue Generation
        crm_leads = []
        if 'crm.lead' in self.env:
            # Strictly only leads where the logged-in user is mapped as the salesperson
            lead_domain = [('active', '=', True), ('user_id', '=', self.env.user.id)]
            user_leads = self.env['crm.lead'].sudo().search(lead_domain, order='name asc')
            for ld in user_leads:
                crm_leads.append({
                    'id': ld.id,
                    'name': ld.name or f"Lead #{ld.id}",
                })

        # 3d. Fetch Assigned Projects based on Allocations for Delivery / Project Execution
        allocated_projects = []
        # Target employee whose timesheet is being viewed/logged (fallback to current employee)
        emp_for_alloc = target_employee or current_employee or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
        if emp_for_alloc and 'project.resource.allocation' in self.env:
            allocs = self.env['project.resource.allocation'].sudo().search([
                '|', ('employee_id', '=', emp_for_alloc.id), ('ssd_id', '=', emp_for_alloc.id)
            ])
            for p in allocs.mapped('project_id').filtered(lambda pr: pr.active):
                if p.id not in [x['id'] for x in allocated_projects]:
                    p_allocs = allocs.filtered(lambda a: a.project_id == p and a.start_date and a.end_date)
                    ranges = [{'start_date': a.start_date.strftime('%Y-%m-%d'), 'end_date': a.end_date.strftime('%Y-%m-%d')} for a in p_allocs]
                    allocated_projects.append({
                        'id': p.id,
                        'name': p.display_name or p.name,
                        'allocations': ranges,
                    })

        # 4. Fetch attendances and desktime logs for target employee
        import pytz
        timezone_str = 'Asia/Kolkata'
        user_tz = pytz.timezone(timezone_str)
        try:
            user_tz = pytz.timezone(timezone_str)
        except Exception:
            user_tz = pytz.timezone('Asia/Kolkata')

        has_attendance = 'hr.attendance' in self.env
        attendances = self.env['hr.attendance']
        if target_employee and has_attendance:
            attendances = self.env['hr.attendance'].sudo().search([
                ('employee_id', '=', target_employee.id),
                ('check_in', '>=', datetime.combine(start_date, datetime.min.time()) - timedelta(days=1)),
                ('check_in', '<=', datetime.combine(end_date, datetime.max.time()) + timedelta(days=1)),
            ])

        dt_logs = self.env['bxi.desktime.log']
        if target_employee:
            dt_logs = self.env['bxi.desktime.log'].sudo().search([
                ('employee_id', '=', target_employee.id),
                ('date', '>=', start_date),
                ('date', '<=', end_date),
            ])

        calendar = target_employee.resource_calendar_id if target_employee else False
        shift_name = calendar.name if calendar else _('No Shift')
        holiday_dates = self._get_public_holiday_dates(target_employee, start_date, end_date, user_tz)
        leave_dates = self._get_leave_dates(target_employee, start_date, end_date)
        attendance_overrides = self._get_attendance_overrides(target_employee, start_date, end_date)

        # 5. Retrieve grid lines for target employee to compute daily totals first
        grid_lines = []
        draft_count = 0
        submitted_count = 0
        approved_count = 0
        refused_count = 0

        grouped = {}
        if target_employee:
            domain = [
                ('employee_id', '=', target_employee.id),
                ('date', '>=', start_date),
                ('date', '<=', end_date),
            ]
            ts_lines = self.env['account.analytic.line'].sudo().search(domain)

            work_ts_lines = ts_lines.filtered(lambda l: not (hasattr(l, 'holiday_id') and l.holiday_id))
            draft_count = len(work_ts_lines.filtered(lambda l: l.state == 'draft'))
            submitted_count = len(work_ts_lines.filtered(lambda l: l.state == 'submitted'))
            approved_count = len(work_ts_lines.filtered(lambda l: l.state == 'approved'))
            refused_count = len(work_ts_lines.filtered(lambda l: l.state == 'refused'))

            # Group timesheets by Category (L1), Activity (L2) & Description (L3)
            for line in ts_lines:
                cat_id = line.timesheet_category_id.id if line.timesheet_category_id else 0
                cat_name = line.timesheet_category_id.name if line.timesheet_category_id else _('Other Work')

                act_id = line.timesheet_activity_id.id if line.timesheet_activity_id else 0
                lead_id = line.lead_id.id if line.lead_id else 0
                proj_id = line.project_id.id if line.project_id else 0
                tsk_id = line.task_id.id if line.task_id else 0

                if line.timesheet_activity_id:
                    act_name = line.timesheet_activity_id.name
                    l2_type = 'activity'
                    l2_id = line.timesheet_activity_id.id
                elif line.lead_id:
                    act_name = line.lead_id.name or line.lead_id.display_name
                    l2_type = 'lead'
                    l2_id = line.lead_id.id
                elif line.project_id:
                    p_name_lower = (line.project_id.name or '').strip().lower()
                    if p_name_lower in ('other activities', 'other project activities'):
                        act_name = _('Other')
                        l2_type = 'activity'
                        l2_id = 'other'
                    else:
                        act_name = line.project_id.display_name or line.project_id.name
                        if line.task_id:
                            act_name = f"{act_name} / {line.task_id.name}"
                        l2_type = 'project'
                        l2_id = line.project_id.id
                elif line.l2_activity_name:
                    act_name = line.l2_activity_name
                    l2_type = 'activity'
                    l2_id = 0
                else:
                    act_name = _('Other')
                    l2_type = 'activity'
                    l2_id = 0

                desc = line.name or ''

                key = (cat_id, l2_type, l2_id, desc)
                if key not in grouped:
                    grouped[key] = {
                        'category_id': cat_id,
                        'category_name': cat_name,
                        'activity_id': act_id,
                        'activity_name': act_name,
                        'l2_type': l2_type,
                        'l2_id': l2_id,
                        'lead_id': lead_id,
                        'project_id': proj_id,
                        'project_name': line.project_id.name if line.project_id else '',
                        'task_id': tsk_id,
                        'task_name': line.task_id.name if line.task_id else '',
                        'description': desc,
                        'days': [0.0] * 7,
                        'states': ['draft'] * 7,
                    }

                day_idx = (line.date - start_date).days
                if 0 <= day_idx < 7:
                    grouped[key]['days'][day_idx] += line.unit_amount
                    grouped[key]['states'][day_idx] = line.state

        # Compute daily totals list
        daily_totals_raw = [0.0] * 7
        for key, val in grouped.items():
            for i in range(7):
                daily_totals_raw[i] += val['days'][i]

        # Dates array for columns (with direct properties and daily totals)
        dates_list = []
        for i in range(7):
            d = start_date + timedelta(days=i)
            
            # Attendance Check-in / Check-out
            day_attendances = []
            for att in attendances:
                if att.check_in:
                    local_in = pytz.utc.localize(att.check_in).astimezone(user_tz)
                    if local_in.date() == d:
                        day_attendances.append(att)

            check_in_time = ''
            check_out_time = ''
            check_in_location = '-'
            check_out_location = '-'

            if day_attendances:
                earliest_att = min(day_attendances, key=lambda a: a.check_in)
                if earliest_att.check_in:
                    check_in_time = self._format_time_12h(earliest_att.check_in, user_tz)
                check_in_location = self._get_attendance_location(earliest_att, 'in')

                atts_with_checkout = [a for a in day_attendances if a.check_out]
                if atts_with_checkout:
                    latest_att = max(atts_with_checkout, key=lambda a: a.check_out)
                    check_out_time = self._format_time_12h(latest_att.check_out, user_tz)
                check_out_location = self._get_attendance_location(latest_att, 'out')

            # DeskTime Productive Hours
            dt_log = dt_logs.filtered(lambda l: l.date == d)
            prod_h = dt_log[0].productive_hours if (dt_log and dt_log[0].productive_hours) else 0.0
            prod_hours_str = self._float_to_time(prod_h)
            shift_prod_h = dt_log[0].shift_productive_hours if dt_log else 0.0

            # Shift Hours
            if calendar:
                day_str = str(d.weekday())
                day_atts = calendar.attendance_ids.filtered(lambda a: a.dayofweek == day_str)
                if 'date_from' in day_atts._fields:
                    day_atts = day_atts.filtered(lambda a: (not a.date_from or a.date_from <= d) and (not a.date_to or a.date_to >= d))
                # Lunch break included, same as the shift wise production hours
                day_shift_h = sum(a.hour_to - a.hour_from for a in day_atts if not a.display_type)
            else:
                day_shift_h = 0.0

            day_status = self._get_day_status(target_employee, d, holiday_dates, leave_dates)

            override = attendance_overrides.get((target_employee.id, d)) if target_employee else None
            if override:
                shift_prod_h = override['shift_prod']
                day_status = override['status'] or day_status

            if day_shift_h > 0:
                shift_hours_str = f"{shift_name} ({self._float_to_time(day_shift_h)})"
            else:
                shift_hours_str = "Off (0:00)"

            # Check for approved/validated leave covering this date
            leave_rec = False
            try:
                leave_rec = self.env['hr.leave'].sudo().search([
                    ('employee_id', '=', target_employee.id if target_employee else False),
                    ('request_date_from', '<=', d),
                    ('request_date_to', '>=', d),
                    ('state', 'not in', ('draft', 'cancel', 'refuse')),
                ], limit=1)
            except Exception:
                leave_rec = False

            dates_list.append({
                'date_str': d.strftime('%Y-%m-%d'),
                'day_name': d.strftime('%A'),
                'day_date': f"{d.month}/{d.day}/{d.year}",
                'is_today': d == fields.Date.context_today(
                    self.with_context(tz='Asia/Kolkata')
                ),
                'check_in': check_in_time or '-',
                'check_out': check_out_time or '-',
                'check_in_location': check_in_location,
                'check_out_location': check_out_location,
                'prod_hours': prod_hours_str,
                'shift_hours': shift_hours_str,
                'prod_hours_raw': prod_h,
                'shift_prod_hours': self._float_to_time(shift_prod_h),
                'shift_prod_hours_raw': shift_prod_h,
                'shift_hours_raw': day_shift_h,
                'day_status': day_status,
                'daily_total': self._float_to_time(daily_totals_raw[i]),
                'leave': {
                    'id': leave_rec.id if leave_rec else False,
                    'name': leave_rec.name if leave_rec else False,
                    'holiday_status': leave_rec.holiday_status_id.name if leave_rec and leave_rec.holiday_status_id else False,
                    'state': leave_rec.state if leave_rec else False,
                } if leave_rec else False,
            })

        # Calculate totals
        total_prod_raw = sum(x['prod_hours_raw'] for x in dates_list)
        total_prod_str = self._float_to_time(total_prod_raw)

        total_shift_prod_str = self._float_to_time(sum(x['shift_prod_hours_raw'] for x in dates_list))

        total_shift_raw = sum(x['shift_hours_raw'] for x in dates_list)
        total_shift_str = self._float_to_time(total_shift_raw)

        # Build grid lines list with days_data structured list
        for idx, (key, val) in enumerate(grouped.items()):
            days_str = [self._float_to_time(h) for h in val['days']]
            row_total = sum(val['days'])
            row_total_str = self._float_to_time(row_total)

            p_id = val.get('project_id')
            p_name = val.get('project_name') or ''
            act_name = val.get('activity_name') or ''
            is_other = (
                val.get('l2_id') == 'other' or
                act_name.strip().lower() == 'other' or
                p_name.strip().lower() in ('other activities', 'other project activities', 'other')
            )
            alloc_ranges = []
            if not is_other and p_id and target_employee and 'project.resource.allocation' in self.env:
                p_allocs = self.env['project.resource.allocation'].sudo().search([
                    '|', ('employee_id', '=', target_employee.id), ('ssd_id', '=', target_employee.id),
                    ('project_id', '=', p_id),
                ])
                alloc_ranges = [(a.start_date, a.end_date) for a in p_allocs if a.start_date and a.end_date]

            days_data = []
            for i, d_dict in enumerate(dates_list):
                d_obj = start_date + timedelta(days=i)
                is_outside_alloc = False
                if not is_other and p_id and alloc_ranges:
                    is_outside_alloc = not any(s <= d_obj <= e for s, e in alloc_ranges)

                days_data.append({
                    'hours': days_str[i],
                    'hours_raw': val['days'][i],
                    'date_str': d_dict['date_str'],
                    'is_today': d_dict['is_today'],
                    'state': val['states'][i],
                    'leave': d_dict.get('leave') if d_dict else False,
                    'is_outside_allocation': is_outside_alloc,
                })

            grid_lines.append({
                'index': idx,
                'category_id': val['category_id'],
                'category_name': val['category_name'],
                'activity_id': val['activity_id'],
                'activity_name': val['activity_name'],
                'l2_type': val['l2_type'],
                'l2_id': val['l2_id'],
                'lead_id': val['lead_id'],
                'project_id': val['project_id'],
                'project_name': val['project_name'],
                'task_id': val['task_id'],
                'task_name': val['task_name'],
                'description': val['description'],
                'days_data': days_data,
                'total': row_total_str,
                'total_raw': row_total,
            })

        # 6. Generate team summary (ONLY count Approved timesheets, include Check-in/Check-out per employee)
        team_summary = []
        if filter_type == 'team' and (is_manager or is_hr or is_admin):
            # For a manager: show only direct reports; for HR/admin: all employees in allowed companies
            if is_admin or is_hr:
                team_members = allowed_employees
            else:
                # Manager: their own record + subordinates in allowed companies
                team_members = current_employee + subordinates if current_employee else subordinates

            has_attendance = 'hr.attendance' in self.env
            all_attendances = self.env['hr.attendance']
            if has_attendance:
                all_attendances = self.env['hr.attendance'].sudo().search([
                    ('employee_id', 'in', team_members.ids),
                    ('employee_id.company_id', 'in', allowed_company_ids),
                    ('check_in', '>=', datetime.combine(start_date, datetime.min.time()) - timedelta(days=1)),
                    ('check_in', '<=', datetime.combine(end_date, datetime.max.time()) + timedelta(days=1)),
                ])

            all_dt_logs = self.env['bxi.desktime.log'].sudo().search([
                ('employee_id', 'in', team_members.ids),
                ('employee_id.company_id', 'in', allowed_company_ids),
                ('date', '>=', start_date),
                ('date', '<=', end_date),
            ])

            team_holiday_dates = self._get_public_holiday_dates(team_members, start_date, end_date, user_tz)
            team_leave_dates = self._get_leave_dates(team_members, start_date, end_date)
            team_attendance_overrides = self._get_attendance_overrides(team_members, start_date, end_date)

            # Fetch ONLY approved timesheet lines — scoped to company
            domain = [
                ('employee_id', 'in', team_members.ids),
                ('company_id', 'in', allowed_company_ids),
                ('date', '>=', start_date),
                ('date', '<=', end_date),
                ('state', '=', 'approved'),
            ]
            lines = self.env['account.analytic.line'].search(domain)

            for member in team_members:
                member_lines = lines.filtered(lambda l: l.employee_id.id == member.id)
                day_hours = [0.0] * 7
                for line in member_lines:
                    day_idx = (line.date - start_date).days
                    if 0 <= day_idx < 7:
                        day_hours[day_idx] += line.unit_amount

                day_hours_str = [self._float_to_time(h) for h in day_hours]
                total_hours = sum(day_hours)
                total_hours_str = self._float_to_time(total_hours)

                # Fetch checkin / checkout times for member
                member_atts = all_attendances.filtered(lambda a: a.employee_id.id == member.id)
                member_dt_logs = all_dt_logs.filtered(lambda l: l.employee_id.id == member.id)
                total_member_prod = 0.0
                total_member_shift_prod = 0.0

                day_data = []
                for idx, d_dict in enumerate(dates_list):
                    d_val = datetime.strptime(d_dict['date_str'], '%Y-%m-%d').date()

                    day_attendances = []
                    for att in member_atts:
                        if att.check_in:
                            local_in = pytz.utc.localize(att.check_in).astimezone(user_tz)
                            if local_in.date() == d_val:
                                day_attendances.append(att)

                    check_in_time = ''
                    check_out_time = ''

                    if day_attendances:
                        earliest_att = min(day_attendances, key=lambda a: a.check_in)
                        if earliest_att.check_in:
                            check_in_time = self._format_time_12h(earliest_att.check_in, user_tz)
                        check_in_location = self._get_attendance_location(earliest_att, 'in')

                        atts_with_checkout = [a for a in day_attendances if a.check_out]
                        if atts_with_checkout:
                            latest_att = max(atts_with_checkout, key=lambda a: a.check_out)
                            check_out_time = self._format_time_12h(latest_att.check_out, user_tz)
                        check_out_location = self._get_attendance_location(latest_att, 'out')

                    day_dt_log = member_dt_logs.filtered(lambda l: l.date == d_val)[:1]
                    member_prod = day_dt_log.productive_hours
                    member_shift_prod = day_dt_log.shift_productive_hours
                    member_day_status = self._get_day_status(member, d_val, team_holiday_dates, team_leave_dates)
                    override = team_attendance_overrides.get((member.id, d_val))
                    if override:
                        member_shift_prod = override['shift_prod']
                        member_day_status = override['status'] or member_day_status
                    total_member_prod += member_prod
                    total_member_shift_prod += member_shift_prod

                    day_data.append({
                        'date_str': d_dict['date_str'],
                        'check_in': check_in_time or '-',
                        'check_out': check_out_time or '-',
                        'check_in_location': check_in_location,
                        'check_out_location': check_out_location,
                        'hours': day_hours_str[idx],
                        'prod_hours': self._float_to_time(member_prod),
                        'prod_hours_raw': member_prod,
                        'shift_prod_hours': self._float_to_time(member_shift_prod),
                        'shift_prod_hours_raw': member_shift_prod,
                        'day_status': member_day_status,
                        'leave': False,
                        'is_today': d_dict['is_today']
                    })

                team_summary.append({
                    'employee_id': member.id,
                    'employee_name': member.name,
                    'day_hours': day_hours_str,
                    'total_hours': total_hours_str,
                    'total_hours_raw': total_hours,
                    'total_prod_hours': self._float_to_time(total_member_prod),
                    'total_shift_prod_hours': self._float_to_time(total_member_shift_prod),
                    'day_data': day_data,
                })

        overall_total = sum(daily_totals_raw)
        overall_total_str = self._float_to_time(overall_total)

        employee_options = [{
            'id': emp.id,
            'name': emp.name,
            'is_current': emp.id == current_employee.id if current_employee else False
        } for emp in allowed_employees]

        # Check if the logged-in user is a manager of the target employee
        is_target_employee_manager = False
        if current_employee and target_employee:
            is_target_employee_manager = target_employee.parent_id.id == current_employee.id

        return {
            'employee_id': target_employee.id if target_employee else False,
            'employee_name': target_employee.name if target_employee else '',
            'is_manager': is_manager,
            'is_hr': is_hr,
            'is_admin': is_admin,
            'is_target_employee_manager': is_target_employee_manager,
            'is_past_week': is_past_week,
            'dates': dates_list,
            'grid_lines': grid_lines,
            'overall_total': overall_total_str,
            'overall_total_raw': overall_total,
            'employee_options': employee_options,
            'team_summary': team_summary,
            'projects': projects,
            'tasks': tasks,
            'filter_type': filter_type,
            'start_date_str': start_date.strftime('%Y-%m-%d'),
            'end_date_str': end_date.strftime('%Y-%m-%d'),
            'draft_count': draft_count,
            'submitted_count': submitted_count,
            'approved_count': approved_count,
            'refused_count': refused_count,
            'total_prod_str': total_prod_str,
            'total_shift_prod_str': total_shift_prod_str,
            'total_shift_str': total_shift_str,
            'categories': categories_data,
            'crm_leads': crm_leads,
            'allocated_projects': allocated_projects,
        }

    def _format_time_12h(self, dt, tz):
        """Format datetime to 12-hour format with AM/PM (e.g. 9:58 AM)."""
        if not dt:
            return ''
        import pytz
        dt_utc = pytz.utc.localize(dt) if not dt.tzinfo else dt
        local_dt = dt_utc.astimezone(tz)
        formatted = local_dt.strftime('%I:%M %p')
        if formatted.startswith('0'):
            formatted = formatted[1:]
        return formatted

    def _get_public_holiday_dates(self, employees, start_date, end_date, tz):
        """Public holidays (global time off of the working schedule) as {employee_id: {dates}}."""
        result = {emp.id: set() for emp in employees}
        if not employees:
            return result
        holidays = self.env['resource.calendar.leaves'].sudo().search([
            ('resource_id', '=', False),
            ('company_id', 'in', employees.company_id.ids + [False]),
            ('date_from', '<', datetime.combine(end_date + timedelta(days=2), datetime.min.time())),
            ('date_to', '>', datetime.combine(start_date - timedelta(days=1), datetime.min.time())),
        ])
        for emp in employees:
            calendar = emp.resource_calendar_id
            emp_tz = pytz.timezone(calendar.tz) if calendar and calendar.tz else tz
            for holiday in holidays:
                if holiday.calendar_id and holiday.calendar_id != calendar:
                    continue
                if holiday.company_id and holiday.company_id != emp.company_id:
                    continue
                day = pytz.utc.localize(holiday.date_from).astimezone(emp_tz).date()
                last_day = pytz.utc.localize(holiday.date_to).astimezone(emp_tz).date()
                while day <= last_day:
                    if start_date <= day <= end_date:
                        result[emp.id].add(day)
                    day += timedelta(days=1)
        return result

    def _get_leave_dates(self, employees, start_date, end_date):
        """Time off days (not refused, cancelled or draft) as {employee_id: {dates}}."""
        result = {emp.id: set() for emp in employees}
        if not employees or 'hr.leave' not in self.env:
            return result
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', employees.ids),
            ('request_date_from', '<=', end_date),
            ('request_date_to', '>=', start_date),
            ('state', 'not in', ('draft', 'cancel', 'refuse')),
        ])
        for leave in leaves:
            day = max(leave.request_date_from, start_date)
            while day <= min(leave.request_date_to, end_date):
                result[leave.employee_id.id].add(day)
                day += timedelta(days=1)
        return result

    def _get_attendance_overrides(self, employees, start_date, end_date):
        """Hook: {(employee_id, date): {'shift_prod': hours, 'status': 'absent'/'lop'/False}}
        replacing the DeskTime shift wise production hours and, when set, the day status."""
        return {}

    def _get_day_status(self, employee, day, holiday_dates, leave_dates):
        """'ph' or 'leave' on a working day of the employee, else False."""
        if not employee or not employee.resource_calendar_id:
            return False
        day_atts = employee.resource_calendar_id.attendance_ids.filtered(
            lambda a: a.dayofweek == str(day.weekday()) and a._is_work_period())
        if 'date_from' in day_atts._fields:
            day_atts = day_atts.filtered(
                lambda a: (not a.date_from or a.date_from <= day) and (not a.date_to or a.date_to >= day))
        if not day_atts:
            return False
        if day in holiday_dates.get(employee.id, ()):
            return 'ph'
        if day in leave_dates.get(employee.id, ()):
            return 'leave'
        return False

    def _get_current_week_start(self):
        today = fields.Date.context_today(
            self.with_context(tz='Asia/Kolkata')
        )
        offset = (today.weekday() + 1) % 7
        return today - timedelta(days=offset)

    def _float_to_time(self, hours):
        """Format 2.5 hours to "2:30"."""
        if not hours or hours <= 0:
            return '0:00'
        mins = round(hours * 60)
        h = mins // 60
        m = mins % 60
        return f'{h}:{m:02d}'

    @api.model
    def save_timesheet_hours(self, employee_id, date_str, amount_str, description=None,
                             category_id=None, activity_id=None, lead_id=None,
                             project_id=None, task_id=None, l2_type=None, l2_id=None):
        """
        Add or update account.analytic.line records with L1 Category, L2 Activity, and L3 Description.
        """
        user = self.env.user
        allowed_company_ids = self.env.companies.ids
        current_employee = self.env['hr.employee'].search([
            ('user_id', '=', user.id),
            ('company_id', 'in', allowed_company_ids),
        ], limit=1)

        is_timesheet_admin = (
            user.has_group('base.group_system') or
            user.has_group('base.group_erp_manager') or
            user.has_group('hr_timesheet.group_timesheet_manager')
        )
        is_timesheet_approver = user.has_group('hr_timesheet.group_hr_timesheet_approver')

        subordinates = self.env['hr.employee']
        if current_employee:
            subordinates = self.env['hr.employee'].search([
                ('parent_id', '=', current_employee.id),
                ('company_id', 'in', allowed_company_ids),
            ])

        has_own_timesheets_only = (
            user.has_group('hr_timesheet.group_hr_timesheet_user') and
            not is_timesheet_approver and
            not is_timesheet_admin
        )

        allowed_employee_ids = []
        if has_own_timesheets_only:
            allowed_employee_ids = [current_employee.id] if current_employee else []
        elif is_timesheet_admin:
            allowed_employee_ids = self.env['hr.employee'].search([
                ('active', '=', True),
                ('company_id', 'in', allowed_company_ids),
            ]).ids
        elif is_timesheet_approver or len(subordinates) > 0:
            allowed_employee_ids = [current_employee.id] if current_employee else []
            allowed_employee_ids += subordinates.ids
        elif current_employee:
            allowed_employee_ids = [current_employee.id]

        target_emp_id = False
        if employee_id:
            try:
                target_emp_id = int(employee_id)
            except (ValueError, TypeError):
                target_emp_id = False
        if not target_emp_id and current_employee:
            target_emp_id = current_employee.id

        if not target_emp_id:
            raise UserError(_('Employee not specified or found.'))

        if target_emp_id not in allowed_employee_ids:
            raise UserError(_('You are not authorized to edit timesheets for this employee.'))

        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        current_week_start = self._get_current_week_start()
        is_manager = is_timesheet_admin or is_timesheet_approver or (current_employee and target_emp_id in subordinates.ids)

        # Only enforce past-week lock for employees with role_band < 8.
        try:
            target_emp = self.env['hr.employee'].browse(target_emp_id)
            target_rb = int(target_emp.role_band) if target_emp and target_emp.role_band else None
        except Exception:
            target_rb = None

        # if target_date < current_week_start and target_rb is not None and target_rb < ROLE_BAND_THRESHOLD:
        #     raise UserError(_("Once a week is crossed, timesheets for the previous week cannot be modified or submitted."))

        # Check if timesheet for this employee and date is already submitted or approved
        # Validate L3 task description word count (max 100 words)
        if description:
            words = description.strip().split()
            if len(words) > 100:
                raise UserError(_("Task description (L3) cannot exceed 100 words (current: %d words).") % len(words))

        # Parse hours
        amount = 0.0
        if amount_str:
            amount_str = str(amount_str).strip()
            if ':' in amount_str:
                parts = amount_str.split(':')
                try:
                    h = int(parts[0])
                    m = int(parts[1]) if len(parts) > 1 else 0
                    amount = h + (m / 60.0)
                except ValueError:
                    amount = 0.0
            else:
                try:
                    amount = float(amount_str)
                except ValueError:
                    amount = 0.0

        if amount > 9.0:
            raise UserError(_("You cannot log more than 9 hours for a single day."))

        # Resolve L1 & L2 references
        cat_id = int(category_id) if category_id else False
        act_id = int(activity_id) if (activity_id and str(activity_id).isdigit()) else False
        ld_id = int(lead_id) if lead_id else False
        proj_id = int(project_id) if project_id else False
        tsk_id = int(task_id) if task_id else False

        if l2_type == 'lead' and l2_id:
            ld_id = int(l2_id)
        elif l2_type == 'project' and l2_id:
            proj_id = int(l2_id)
        elif l2_type == 'activity' and l2_id and str(l2_id).isdigit():
            act_id = int(l2_id)

        # L2 is mandatory rule: If no activity, lead, or project is selected
        if not act_id and not ld_id and not proj_id:
            # Check if an 'Other' activity exists for the selected category
            if cat_id:
                other_act = self.env['timesheet.activity'].sudo().search([
                    ('category_id', '=', cat_id),
                    ('name', '=ilike', 'Other')
                ], limit=1)
                if other_act:
                    act_id = other_act.id
            if not act_id and not ld_id and not proj_id and amount > 0.0:
                raise UserError(_("Activity (L2) is mandatory."))

        # Check if 'Other' is selected for any category:
        # Default project to 'Other Activities'
        is_other_activity = False
        if str(l2_id).lower() == 'other':
            is_other_activity = True
        elif act_id:
            act_obj = self.env['timesheet.activity'].sudo().browse(act_id)
            if act_obj.exists() and act_obj.name and act_obj.name.strip().lower() == 'other':
                is_other_activity = True
        elif proj_id:
            project = self.env['project.project'].sudo().browse(proj_id)
            if project.exists() and (project.name or '').strip().lower() in ('other activities', 'other project activities', 'other'):
                is_other_activity = True

        if is_other_activity:
            target_emp = self.env['hr.employee'].sudo().browse(target_emp_id)
            emp_comp_id = target_emp.company_id.id if target_emp and target_emp.company_id else self.env.company.id
            other_proj, other_task = self._get_or_create_other_project(emp_comp_id)
            proj_id = other_proj.id
            if other_task:
                tsk_id = other_task.id

        # Validate Revenue Generation lead mapping (strictly salesperson == logged-in user)
        # Bypassed completely for 'Other' option so anyone can fill without allocation
        if not is_other_activity and cat_id:
            category = self.env['timesheet.category'].sudo().browse(cat_id)
            if category.exists():
                if (category.is_crm or category.code == 'revenue_generation') and ld_id:
                    lead = self.env['crm.lead'].sudo().browse(ld_id)
                    if lead.exists() and lead.user_id != self.env.user:
                        raise UserError(_("For Revenue Generation, you can only select leads/opportunities where you are mapped as the salesperson."))
                elif (category.is_project or category.code == 'delivery_project') and proj_id:
                    emp_to_check_id = target_emp_id or (current_employee.id if current_employee else False)
                    if emp_to_check_id and 'project.resource.allocation' in self.env:
                        has_alloc = self.env['project.resource.allocation'].sudo().search_count([
                            '|', ('employee_id', '=', emp_to_check_id), ('ssd_id', '=', emp_to_check_id),
                            ('project_id', '=', proj_id),
                        ])
                        if not has_alloc:
                            raise UserError(_("For Delivery / Project Execution, you can only select projects where you are mapped under project resource allocation or SSD mapping."))

        domain = [
            ('employee_id', '=', target_emp_id),
            ('date', '=', target_date),
        ]
        if cat_id:
            domain.append(('timesheet_category_id', '=', cat_id))
        if act_id:
            domain.append(('timesheet_activity_id', '=', act_id))
        if ld_id:
            domain.append(('lead_id', '=', ld_id))
        if proj_id:
            domain.append(('project_id', '=', proj_id))
        if tsk_id:
            domain.append(('task_id', '=', tsk_id))
        if description is not None:
            domain.append(('name', '=', description))

        # existing_line = self.env['account.analytic.line'].search(domain, limit=1)
        AnalyticLine = self.env['account.analytic.line']
        existing_line = AnalyticLine.search(
            domain + [('state', '=', 'refused')],
            limit=1
        )
        if not existing_line:
            existing_line = AnalyticLine.search(domain, limit=1)

        # Fallback to resolve proj_id if not explicitly provided
        if not proj_id and existing_line and existing_line.project_id:
            proj_id = existing_line.project_id.id
        elif not proj_id and tsk_id:
            task = self.env['project.task'].sudo().browse(tsk_id)
            if task.exists() and task.project_id:
                proj_id = task.project_id.id

        # Enforce project allocation date duration and hours cap (bypassed completely for 'Other')
        if not is_other_activity and proj_id and amount > 0.0 and 'project.resource.allocation' in self.env:
            project = self.env['project.project'].sudo().browse(proj_id)
            project_name = project.display_name or project.name or _("Project")
            proj_name_lower = (project.name or '').strip().lower()
            if proj_name_lower not in ('other activities', 'other project activities', 'other'):
                emp_to_check_id = target_emp_id or (current_employee.id if current_employee else False)
                if emp_to_check_id:
                    allocs = self.env['project.resource.allocation'].sudo().search([
                        '|', ('employee_id', '=', emp_to_check_id), ('ssd_id', '=', emp_to_check_id),
                        ('project_id', '=', proj_id),
                    ])
                    if not allocs:
                        raise UserError(_(
                            "You can only fill timesheets for projects where you are allocated under Employee Allocation or SSD Mapping.\n"
                            "No resource allocation found for this employee on project '%s'."
                        ) % project_name)

                    # 1. Date Range Check: system will not allow to fill timesheets before start date or after end date
                    matching_allocs = allocs.filtered(
                        lambda a: a.start_date and a.end_date and a.start_date <= target_date <= a.end_date
                    )
                    if not matching_allocs:
                        date_ranges = ", ".join([
                            f"{a.start_date.strftime('%d-%b-%Y')} to {a.end_date.strftime('%d-%b-%Y')}"
                            for a in allocs if a.start_date and a.end_date
                        ])
                        raise UserError(_(
                            "You can only fill timesheets for project '%s' within your allocated duration (%s).\n"
                            "The system does not allow filling timesheets on %s (outside allocated start and end dates)."
                        ) % (project_name, date_ranges, target_date.strftime('%d-%b-%Y')))

                        # 2. Total Allocated Hours Check for the matching allocation window
                        min_start = min(matching_allocs.mapped('start_date'))
                        max_end = max(matching_allocs.mapped('end_date'))
                        total_allocated_hours = sum(
                            (a.allocated_hours if a.allocated_hours else (a._get_working_days() * 9.0 if hasattr(a, '_get_working_days') else 0.0))
                            for a in matching_allocs
                        )
                        if total_allocated_hours > 0:
                            line_domain = [
                                ('project_id', '=', proj_id),
                                ('employee_id', '=', emp_to_check_id),
                                ('date', '>=', min_start),
                                ('date', '<=', max_end),
                            ]
                            if existing_line:
                                line_domain.append(('id', '!=', existing_line.id))
                            if 'holiday_id' in self.env['account.analytic.line']._fields:
                                line_domain.append(('holiday_id', '=', False))

                            other_lines = self.env['account.analytic.line'].sudo().search(line_domain)
                            existing_logged_hours = sum(other_lines.mapped('unit_amount'))
                            if existing_logged_hours + amount > total_allocated_hours + 0.001:
                                raise UserError(_(
                                    "Total timesheet hours for project '%s' from %s to %s cannot exceed the allocated %.2f hours.\n"
                                    "Already logged: %.2f hrs, Attempting to save: %.2f hrs (Total: %.2f hrs)."
                                ) % (
                                    project_name,
                                    min_start.strftime('%d-%b-%Y'),
                                    max_end.strftime('%d-%b-%Y'),
                                    total_allocated_hours,
                                    existing_logged_hours,
                                    amount,
                                    existing_logged_hours + amount
                                ))

        if existing_line:
            # Block edits on approved or submitted timesheets for non-managers
            if existing_line.state in ('submitted', 'approved') and not is_manager:
                status_str = "submitted for approval" if existing_line.state == 'submitted' else "approved"
                raise UserError(_("You cannot edit a timesheet that has already been %s.") % status_str)

            if amount <= 0.0:
                existing_line.unlink()
            else:
                # Daily total hours check (excluding existing line being updated)
                day_domain = [
                    ('employee_id', '=', target_emp_id),
                    ('date', '=', target_date),
                    ('id', '!=', existing_line.id),
                ]
                if 'holiday_id' in self.env['account.analytic.line']._fields:
                    day_domain.append(('holiday_id', '=', False))
                other_day_lines = self.env['account.analytic.line'].sudo().search(day_domain)
                total_day_hours = sum(other_day_lines.mapped('unit_amount')) + amount
                if total_day_hours > 9.001:
                    raise UserError(_(
                        "Total timesheet hours for %s cannot exceed 9 hours.\n"
                        "Already logged: %.2f hrs, Attempting to save: %.2f hrs, Total: %.2f hrs."
                    ) % (target_date.strftime('%Y-%m-%d'), sum(other_day_lines.mapped('unit_amount')), amount, total_day_hours))

                write_vals = {'unit_amount': amount}
                # If manager refused the timesheet, allow employee to correct and resubmit it
                if existing_line.state == 'refused':
                    write_vals['state'] = 'draft'
                if description is not None:
                    write_vals['name'] = description
                if is_other_activity:
                    if proj_id and existing_line.project_id.id != proj_id:
                        write_vals['project_id'] = proj_id
                    if tsk_id and existing_line.task_id.id != tsk_id:
                        write_vals['task_id'] = tsk_id
                if not existing_line.user_id:
                    target_emp = existing_line.employee_id or self.env['hr.employee'].browse(target_emp_id)
                    write_vals['user_id'] = target_emp.user_id.id if target_emp and target_emp.user_id else self.env.user.id
                if not existing_line.timesheet_category_id and cat_id:
                    write_vals['timesheet_category_id'] = cat_id
                if not existing_line.timesheet_activity_id and act_id:
                    write_vals['timesheet_activity_id'] = act_id
                existing_line.write(write_vals)
        else:
            if amount > 0.0:
                # Daily total hours check for new entry
                day_domain = [
                    ('employee_id', '=', target_emp_id),
                    ('date', '=', target_date),
                ]
                if 'holiday_id' in self.env['account.analytic.line']._fields:
                    day_domain.append(('holiday_id', '=', False))
                existing_day_lines = self.env['account.analytic.line'].sudo().search(day_domain)
                total_day_hours = sum(existing_day_lines.mapped('unit_amount')) + amount
                if total_day_hours > 9.001:
                    raise UserError(_(
                        "Total timesheet hours for %s cannot exceed 9 hours.\n"
                        "Already logged: %.2f hrs, New entry: %.2f hrs, Total: %.2f hrs."
                    ) % (target_date.strftime('%Y-%m-%d'), sum(existing_day_lines.mapped('unit_amount')), amount, total_day_hours))

                target_emp = self.env['hr.employee'].browse(target_emp_id)
                emp_company_id = target_emp.company_id.id or self.env.company.id
                emp_user_id = target_emp.user_id.id if target_emp and target_emp.user_id else self.env.user.id

                vals = {
                    'employee_id': target_emp_id,
                    'user_id': emp_user_id,
                    'date': target_date,
                    'timesheet_category_id': cat_id,
                    'timesheet_activity_id': act_id,
                    'lead_id': ld_id,
                    'project_id': proj_id,
                    'task_id': tsk_id,
                    'unit_amount': amount,
                    'name': description or _("Timesheet entry"),
                    'company_id': emp_company_id,
                    'state': 'draft',
                }
                self.env['account.analytic.line'].with_context(
                    allowed_company_ids=[emp_company_id]
                ).create(vals)

        return True

    def _get_attendance_location(self, attendance, prefix):
        """Get attendance location, falling back to GPS coordinates."""
        if not attendance:
            return '-'

        location = getattr(attendance, f'{prefix}_location', False)

        if location:
            return location

        latitude = getattr(attendance, f'{prefix}_latitude', False)
        longitude = getattr(attendance, f'{prefix}_longitude', False)

        if latitude and longitude:
            return f"{latitude:.6f}, {longitude:.6f}"

        return 'Location not captured'

    @api.model
    def submit_weekly_timesheet(self, employee_id, start_date_str):
        """Submit all draft timesheets for this employee and week."""
        _logger.info("submit_weekly_timesheet called with employee_id=%s start_date_str=%s", employee_id, start_date_str)
        user = self.env.user
        allowed_company_ids = self.env.companies.ids
        current_employee = self.env['hr.employee'].search([
            ('user_id', '=', user.id),
            ('company_id', 'in', allowed_company_ids),
        ], limit=1)
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_approver = user.has_group('hr_timesheet.group_hr_timesheet_approver')
        has_own_timesheets_only = user.has_group('hr_timesheet.group_hr_timesheet_user') and not is_approver and not is_admin

        target_emp_id = False
        if employee_id:
            try:
                target_emp_id = int(employee_id)
            except (ValueError, TypeError):
                target_emp_id = False
        if not target_emp_id and current_employee:
            target_emp_id = current_employee.id

        if not target_emp_id:
            raise UserError(_('Employee not specified or found.'))

        if has_own_timesheets_only and current_employee and target_emp_id != current_employee.id:
            raise UserError(_('You are not authorized to submit timesheets for another employee.'))

        # Verify target employee belongs to an allowed company
        target_emp = self.env['hr.employee'].browse(target_emp_id)
        if target_emp.company_id.id not in allowed_company_ids:
            raise UserError(_('You are not authorized to submit timesheets for this employee.'))

        is_manager = is_admin or is_approver or (current_employee and target_emp_id in self.env['hr.employee'].search([
            ('parent_id', '=', current_employee.id),
            ('company_id', 'in', allowed_company_ids),
        ]).ids)

        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        current_week_start = self._get_current_week_start()

        # if start_date < current_week_start and not is_manager:
        #     raise UserError(_("Once a week is crossed, timesheets for the previous week cannot be submitted."))

        end_date = start_date + timedelta(days=6)
        domain = [
            ('employee_id', '=', target_emp_id),
            ('company_id', 'in', allowed_company_ids),
            ('date', '>=', start_date),
            ('date', '<=', end_date),
            ('state', '=', 'draft'),
        ]
        if 'holiday_id' in self.env['account.analytic.line']._fields:
            domain.append(('holiday_id', '=', False))
        lines = self.env['account.analytic.line'].search(domain)
        if lines:
            lines.action_submit()
        return True

    @api.model
    def approve_weekly_timesheet(self, employee_id, start_date_str):
        """Approve all submitted timesheets for this employee and week."""
        user = self.env.user
        allowed_company_ids = self.env.companies.ids
        current_employee = self.env['hr.employee'].search([
            ('user_id', '=', user.id),
            ('company_id', 'in', allowed_company_ids),
        ], limit=1)
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_approver = user.has_group('hr_timesheet.group_hr_timesheet_approver')
        has_own_timesheets_only = user.has_group('hr_timesheet.group_hr_timesheet_user') and not is_approver and not is_admin

        if has_own_timesheets_only:
            raise UserError(_('Only managers, approvers, or System Admins can approve timesheets.'))

        target_emp_id = False
        if employee_id:
            try:
                target_emp_id = int(employee_id)
            except (ValueError, TypeError):
                target_emp_id = False
        if not target_emp_id and current_employee:
            target_emp_id = current_employee.id

        if not target_emp_id:
            raise UserError(_('Employee not specified or found.'))

        # Verify target employee belongs to an allowed company
        target_emp = self.env['hr.employee'].browse(target_emp_id)
        if target_emp.company_id.id not in allowed_company_ids:
            raise UserError(_('You are not authorized to approve timesheets for this employee.'))

        is_manager = is_admin or is_approver or (current_employee and target_emp_id in self.env['hr.employee'].search([
            ('parent_id', '=', current_employee.id),
            ('company_id', 'in', allowed_company_ids),
        ]).ids)

        if not is_manager:
            raise UserError(_('Only the employee\'s manager, HR officers, or System Admins can approve timesheets.'))

        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = start_date + timedelta(days=6)
        domain = [
            ('employee_id', '=', target_emp_id),
            ('company_id', 'in', allowed_company_ids),
            ('date', '>=', start_date),
            ('date', '<=', end_date),
            ('state', '=', 'submitted'),
        ]
        if 'holiday_id' in self.env['account.analytic.line']._fields:
            domain.append(('holiday_id', '=', False))
        lines = self.env['account.analytic.line'].search(domain)
        if lines:
            lines.action_approve()
            total_hours = sum(lines.mapped('unit_amount'))
            period_str = f"{start_date.strftime('%d %b %Y')} to {end_date.strftime('%d %b %Y')}"
            approver_name = current_employee.name if current_employee else user.name
            self._send_timesheet_email_notification(target_emp, period_str, round(total_hours, 2), 'approve', approver_name=approver_name)
        return True

    @api.model
    def refuse_weekly_timesheet(self, employee_id, start_date_str):
        """Refuse all submitted timesheets for this employee and week."""
        user = self.env.user
        allowed_company_ids = self.env.companies.ids
        current_employee = self.env['hr.employee'].search([
            ('user_id', '=', user.id),
            ('company_id', 'in', allowed_company_ids),
        ], limit=1)
        is_admin = user.has_group('base.group_system') or user.has_group('base.group_erp_manager') or user.has_group('hr_timesheet.group_timesheet_manager')
        is_approver = user.has_group('hr_timesheet.group_hr_timesheet_approver')
        has_own_timesheets_only = user.has_group('hr_timesheet.group_hr_timesheet_user') and not is_approver and not is_admin

        if has_own_timesheets_only:
            raise UserError(_('Only managers, approvers, or System Admins can refuse timesheets.'))

        target_emp_id = False
        if employee_id:
            try:
                target_emp_id = int(employee_id)
            except (ValueError, TypeError):
                target_emp_id = False
        if not target_emp_id and current_employee:
            target_emp_id = current_employee.id

        if not target_emp_id:
            raise UserError(_('Employee not specified or found.'))

        # Verify target employee belongs to an allowed company
        target_emp = self.env['hr.employee'].browse(target_emp_id)
        if target_emp.company_id.id not in allowed_company_ids:
            raise UserError(_('You are not authorized to refuse timesheets for this employee.'))

        is_manager = is_admin or is_approver or (current_employee and target_emp_id in self.env['hr.employee'].search([
            ('parent_id', '=', current_employee.id),
            ('company_id', 'in', allowed_company_ids),
        ]).ids)

        if not is_manager:
            raise UserError(_('Only the employee\'s manager, HR officers, or System Admins can refuse timesheets.'))

        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = start_date + timedelta(days=6)
        domain = [
            ('employee_id', '=', target_emp_id),
            ('company_id', 'in', allowed_company_ids),
            ('date', '>=', start_date),
            ('date', '<=', end_date),
            ('state', '=', 'submitted'),
        ]
        if 'holiday_id' in self.env['account.analytic.line']._fields:
            domain.append(('holiday_id', '=', False))
        lines = self.env['account.analytic.line'].search(domain)
        if lines:
            lines.action_refuse()
            total_hours = sum(lines.mapped('unit_amount'))
            period_str = f"{start_date.strftime('%d %b %Y')} to {end_date.strftime('%d %b %Y')}"
            approver_name = current_employee.name if current_employee else user.name
            self._send_timesheet_email_notification(target_emp, period_str, round(total_hours, 2), 'refuse', approver_name=approver_name)
        return True

    @api.model
    def _send_timesheet_email_notification(self, employee, date_range_str, total_hours, action_type, approver_name=None):
        """
        Send email notifications for timesheet submission, approval, and refusal.
        action_type: 'submit' (notify manager), 'approve' (notify employee), 'refuse' (notify employee)
        """
        if not employee:
            return

        company = employee.company_id or self.env.company

        try:
            if action_type == 'submit':
                # Notify direct manager only; do not fallback to higher-level approvers
                manager = employee.parent_id
                manager_name = manager.name if manager else 'Manager'
                manager_email = (manager.work_email or (manager.user_id and manager.user_id.email)) if manager else False

                if not manager_email:
                    _logger.warning(
                        f"BXI Timesheet: Direct manager {manager_name} has no configured email for employee {employee.name}. Skipping submission notification."
                    )
                    return

                # Create an Odoo activity for the direct manager, similar to time-off approval tasks.
                if manager and manager.user_id:
                    try:
                        activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
                        if activity_type:
                            existing_activity = self.env['mail.activity'].sudo().search([
                                ('res_model', '=', 'hr.employee'),
                                ('res_id', '=', employee.id),
                                ('activity_type_id', '=', activity_type.id),
                                ('user_id', '=', manager.user_id.id),
                                ('summary', '=', f"Timesheet approval for {employee.name}"),
                            ], limit=1)
                            if not existing_activity:
                                self.env['mail.activity'].sudo().create({
                                    'res_model_id': self.env['ir.model']._get('hr.employee').id,
                                    'res_id': employee.id,
                                    'activity_type_id': activity_type.id,
                                    'user_id': manager.user_id.id,
                                    'summary': f"Timesheet approval for {employee.name}",
                                    'note': f"{employee.name} submitted a timesheet for {date_range_str} ({total_hours} hrs). Please review and approve.",
                                    'date_deadline': fields.Date.today() + timedelta(days=1),
                                })
                    except Exception as e:
                        _logger.warning(f"BXI Timesheet: Failed to create approval activity for manager {manager_name}: {str(e)}")

                subject = f"[Timesheet Submission] {employee.name} submitted timesheet for {date_range_str}"
                body_html = f"""
                    <div style="font-family: 'Segoe UI', Helvetica, Arial, sans-serif; padding: 25px; color: #1e293b; max-width: 600px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
                        <h2 style="color: #4f46e5; margin-top: 0; font-size: 20px;">Timesheet Submitted for Approval</h2>
                        <p style="font-size: 14px; line-height: 1.6;">Dear <strong>{manager_name}</strong>,</p>
                        <p style="font-size: 14px; line-height: 1.6;">Employee <strong>{employee.name}</strong> ({employee.department_id.name or 'General'}) has submitted their timesheet for <strong>{date_range_str}</strong> for your review and approval. Kindly check and approve.</p>
                        
                        <table style="width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 14px;">
                            <tr style="background: #f8fafc;">
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left; width: 40%;">Employee Name</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong>{employee.name}</strong></td>
                            </tr>
                            <tr>
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left;">Department</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;">{employee.department_id.name or 'N/A'}</td>
                            </tr>
                            <tr style="background: #f8fafc;">
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left;">Respective Days / Period</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong>{date_range_str}</strong></td>
                            </tr>
                            <tr>
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left;">Total Logged Hours</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong style="color: #4f46e5;">{total_hours} hrs</strong></td>
                            </tr>
                        </table>

                        <p style="font-size: 14px; line-height: 1.6;">Kindly log in to your Odoo Timesheet Dashboard to review and approve this submission.</p>
                        <hr style="border: none; border-top: 1px solid #e2e8f0; margin-top: 25px;"/>
                        <p style="font-size: 12px; color: #64748b; margin-bottom: 0;">This is an automated notification from {company.name} Timesheet System.</p>
                    </div>
                """
                self.env['mail.mail'].sudo().create({
                    'subject': subject,
                    'body_html': body_html,
                    'email_to': manager_email,
                    'email_from': 'hrsupport@bxitech.com',
                }).send()

            elif action_type == 'approve':
                # Notify Employee
                emp_email = employee.work_email or (employee.user_id and employee.user_id.email)
                if not emp_email:
                    _logger.warning(f"BXI Timesheet: No email found for employee {employee.name}")
                    return

                subject = f"[Timesheet Approved] Your timesheet for {date_range_str} has been approved"
                body_html = f"""
                    <div style="font-family: 'Segoe UI', Helvetica, Arial, sans-serif; padding: 25px; color: #1e293b; max-width: 600px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
                        <h2 style="color: #10b981; margin-top: 0; font-size: 20px;">Timesheet Approved</h2>
                        <p style="font-size: 14px; line-height: 1.6;">Dear <strong>{employee.name}</strong>,</p>
                        <p style="font-size: 14px; line-height: 1.6;">Your timesheet for <strong>{date_range_str}</strong> ({total_hours} hrs) has been <span style="color: #10b981; font-weight: bold;">APPROVED</span> by <strong>{approver_name or 'Management'}</strong>.</p>
                        
                        <table style="width: 100%; border-collapse: collapse; margin: 20px 0; font-size: 14px;">
                            <tr style="background: #f8fafc;">
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left; width: 40%;">Approved Period</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong>{date_range_str}</strong></td>
                            </tr>
                            <tr>
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left;">Total Approved Hours</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong style="color: #10b981;">{total_hours} hrs</strong></td>
                            </tr>
                            <tr style="background: #f8fafc;">
                                <th style="padding: 10px 14px; border: 1px solid #cbd5e1; text-align: left;">Approved By</th>
                                <td style="padding: 10px 14px; border: 1px solid #cbd5e1;"><strong>{approver_name or 'Management'}</strong></td>
                            </tr>
                        </table>

                        <hr style="border: none; border-top: 1px solid #e2e8f0; margin-top: 25px;"/>
                        <p style="font-size: 12px; color: #64748b; margin-bottom: 0;">This is an automated notification from {company.name} Timesheet System.</p>
                    </div>
                """
                self.env['mail.mail'].sudo().create({
                    'subject': subject,
                    'body_html': body_html,
                    'email_to': emp_email,
                    'email_from': 'hrsupport@bxitech.com',
                }).send()

            elif action_type == 'refuse':
                # Notify Employee
                emp_email = employee.work_email or (employee.user_id and employee.user_id.email)
                if not emp_email:
                    return

                subject = f"[Timesheet Refused] Your timesheet for {date_range_str} has been refused"
                body_html = f"""
                    <div style="font-family: 'Segoe UI', Helvetica, Arial, sans-serif; padding: 25px; color: #1e293b; max-width: 600px; border: 1px solid #e2e8f0; border-radius: 12px; background-color: #ffffff;">
                        <h2 style="color: #ef4444; margin-top: 0; font-size: 20px;">Timesheet Refused</h2>
                        <p style="font-size: 14px; line-height: 1.6;">Dear <strong>{employee.name}</strong>,</p>
                        <p style="font-size: 14px; line-height: 1.6;">Your timesheet for <strong>{date_range_str}</strong> ({total_hours} hrs) has been <span style="color: #ef4444; font-weight: bold;">REFUSED</span> by <strong>{approver_name or 'Management'}</strong>.</p>
                        <p style="font-size: 14px; line-height: 1.6;">Please review your timesheet lines and contact your reporting manager if you have questions.</p>
                        <hr style="border: none; border-top: 1px solid #e2e8f0; margin-top: 25px;"/>
                        <p style="font-size: 12px; color: #64748b; margin-bottom: 0;">This is an automated notification from {company.name} Timesheet System.</p>
                    </div>
                """
                self.env['mail.mail'].sudo().create({
                    'subject': subject,
                    'body_html': body_html,
                    'email_to': emp_email,
                    'email_from': 'hrsupport@bxitech.com',
                }).send()

        except Exception as e:
            _logger.error(f"BXI Timesheet: Failed to send notification email ({action_type}) for employee {employee.name}: {str(e)}")




