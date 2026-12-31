import base64
import random
import secrets
import token
from venv import logger

import requests

from odoo import models, fields, _, api
from odoo.exceptions import UserError, ValidationError
from datetime import date, timedelta

class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    version_id = fields.Many2one('hr.version', groups="base.group_user")
    current_version_id = fields.Many2one('hr.version', groups="base.group_user")
    work_location_address = fields.Char(
        string="Work Location Address",
        # compute="_compute_work_location_address",
        store=False,
    )

    # def _compute_work_location_address(self):
    #     for employee in self:
    #         employee.work_location_address = (
    #             employee.work_location_id.address
    #             if employee.work_location_id
    #             else False
    #         )
    is_contractor = fields.Boolean(
        string="Is Contractor",
        compute="_compute_is_contractor",
        help="Technical field used to show/hide contractor-specific UI "
             "elements without requiring direct access to the group-"
             "restricted 'employee_type' field.",
    )
    bxi_offer_letter = fields.Many2many(
        'ir.attachment',
        'hr_employee_bxi_offer_letter_rel',
        'employee_id',
        'attachment_id',
        string='BXI Offer Letter',
    )
    employee_code = fields.Char(string="Employee Code")
    pa_name = fields.Char(string="PA Name")  
    psa = fields.Char(string="PSA")
    disp = fields.Char(string="DISP")
    role_band = fields.Char(string="Role Band")  

    # Organisation hierarchy (L1 is the most senior). Used by policy approval matrices.
    l1_head_id = fields.Many2one('hr.employee', string='L1 Head', tracking=True, groups='hr.group_hr_user')
    l2_head_id = fields.Many2one('hr.employee', string='L2 Head', tracking=True, groups='hr.group_hr_user')
    l3_head_id = fields.Many2one('hr.employee', string='L3 Head', tracking=True, groups='hr.group_hr_user')
    l4_head_id = fields.Many2one('hr.employee', string='L4 Head', tracking=True, groups='hr.group_hr_user')
    aadhar_card = fields.Char(string="Aadhar Card")
    emp_category = fields.Char(string="EMP Category")
    emp_skill_category = fields.Char(string="EMP Skill Category")
    manager_emp_code = fields.Char(string="Manager EMP Code")
    medical_insurance_no = fields.Char(string="Medical Insurance No.")
    bank_ifsc = fields.Char(string="IFSC Code", compute="_compute_bank_details", inverse="_inverse_bank_details", store=True)
    bank_document = fields.Binary(string="Cancelled Cheque/Passbook Front Page")  
    bank_document_filename = fields.Char(
        string="Bank Document Filename"
    )
    bank_account_number = fields.Char(string="Bank Acoount Number", compute="_compute_bank_details", inverse="_inverse_bank_details", store=True)
    bank_name = fields.Char(string="Bank Name", compute="_compute_bank_details", inverse="_inverse_bank_details", store=True)
    nps_contribution = fields.Monetary(
        string="NPS Contribution",
        help="Employee NPS contribution amount",
        currency_field="currency_id"
    )  

    # Indian Payroll & Government Identification Fields
    l10n_in_pan = fields.Char(string="PAN Number", help="Permanent Account Number")
    l10n_in_uan = fields.Char(string="UAN Number", help="Universal Account Number for EPF")
    epf_number = fields.Char(string="EPF / PF / Pension No", help="Employee Provident Fund Number")
    pf_number = fields.Char(string="PF Number", compute="_compute_pf_number", inverse="_inverse_pf_number", store=True)
    l10n_in_esic_number = fields.Char(string="ESIC Number", help="Employee State Insurance Corporation Number")
    emp_date_of_joining = fields.Date(string="Date of Joining")
    sex = fields.Selection([
        ('male', 'Male'),
        ('female', 'Female'),
        ('other', 'Other'),
    ], string="Gender (Sex)")

    # Standard & Monthly Payroll Computation Fields
    l10n_in_basic_salary_amount = fields.Monetary(string="Basic Salary Amount", currency_field="currency_id")
    l10n_in_hra = fields.Monetary(string="HRA Amount", currency_field="currency_id")
    l10n_in_fixed_allowance = fields.Monetary(string="Flexible / Special Allowance", currency_field="currency_id")
    l10n_in_pf_employer_amount = fields.Monetary(string="Employer EPF Monthly", currency_field="currency_id")
    l10n_in_pf_employee_amount = fields.Monetary(string="Employee EPF Monthly", currency_field="currency_id")
    l10n_in_tds = fields.Monetary(string="Monthly TDS Amount", currency_field="currency_id")
    date_of_leaving = fields.Date(string="Date of Leaving")
    is_fnf_done = fields.Boolean(string="Is F&F Done", default=False)
    re_hire = fields.Boolean(string="Re-Hire", default=False)
    rehire_not_description = fields.Text(string="Rehire Remarks")
    departure_reason_id = fields.Many2one(
        "hr.departure.reason",
        string="Departure Reason",
    )
    employee_fnf_attachment_ids = fields.Many2many(
        'ir.attachment',
        'hr_employee_attachment_rel',
        'employee_id',
        'attachment_id',
        string='Employee Pending F&FAttachments',
        help='Upload multiple employee documents.'
    )
    departure_description = fields.Selection(
        selection=[
            ('better_opportunity', 'Better Opportunity'),
            ('career_growth', 'Career Growth'),
            ('higher_studies', 'Higher Studies'),
            ('personal_reasons', 'Personal Reasons'),
            ('health_reasons', 'Health Reasons'),
            ('work_life_balance', 'Work-Life Balance'),
            ('compensation', 'Compensation'),
            ('performance', 'Performance'),
            ('misconduct', 'Misconduct'),
        ],
        string="Departure Description",
    )
    is_rehire = fields.Boolean(
        string="Is Rehire",
        default=False,
    )
    experience_letter_attachment_id = fields.Many2one(
        "ir.attachment",
        string="Generated Experience Letter",
        copy=False,
    )
    experience_letter_filename = fields.Char(
        string="Generated Experience Letter Filename",
        copy=False,
    )

    signed_experience_letter = fields.Binary(
        string="Signed Experience Letter",
        attachment=True,
        copy=False,
    )

    signed_experience_letter_filename = fields.Char(
        string="Signed Experience Letter Filename",
        copy=False,
    )
    portal_reset_token = fields.Char(
        string="Portal Reset Token",
        copy=False,
    )
    portal_reset_token_expiry = fields.Datetime(
        string="Portal Reset Token Expiry",
        copy=False,
    )
    form_16 = fields.Binary(
        string="Form 16",
        attachment=True,
        copy=False,
    )

    form_16_filename = fields.Char(
        string="Form 16 Filename",
        copy=False,
    )
    portal_access = fields.Boolean(
        string="Portal Access",
        default=False,
        copy=False,
    )
    is_pf_done = fields.Boolean(
        string="PF exit Initiated",
        default=False,
        copy=False,
    )

    def _sync_portal_access_to_alumni(self):
        url = "https://alumni.bxiventures.com/api/alumni/employee/update-access"
        for employee in self:
            payload = {
                "employee_id": employee.id,
                "portal_access": employee.portal_access,
            }
            try:
                response = requests.post(
                    url,
                    json=payload,
                    timeout=10,
                )
                logger.info(
                    "Portal access API | employee=%s | status=%s | response=%s",
                    employee.id,
                    response.status_code,
                    response.text,
                )   
            except requests.RequestException as e:
                logger.exception(
                    "Portal access API error for employee %s: %s",
                    employee.id,
                    e,
                )


    def write(self, vals):
        result = super().write(vals)
        if "portal_access" in vals:
            self._sync_portal_access_to_alumni()
        return result

    def action_generate_experience_letter(self):
        self.ensure_one()

        if not self.date_of_leaving:
            raise UserError(
                _("Relieving date is required to generate the Experience Letter.")
            )

        pdf_content, _ = self.env["ir.actions.report"].sudo()._render_qweb_pdf(
            "bxi_hr_employee.action_report_employee_experience_letter",
            [self.id],
        )
        if self.experience_letter_attachment_id:
            self.experience_letter_attachment_id.unlink()
        attachment = self.env["ir.attachment"].sudo().create({
            "name": "Experience and Relieving Letter - %s.pdf" % self.name,
            "type": "binary",
            "datas": base64.b64encode(pdf_content),
            "res_model": "hr.employee",
            "res_id": self.id,
            "mimetype": "application/pdf",
        })
        self.experience_letter_attachment_id = attachment.id
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }

    @api.depends('employee_type')
    def _compute_is_contractor(self):
        for rec in self:
            rec.is_contractor = rec.employee_type == 'contractor'

    @api.depends('epf_number')
    def _compute_pf_number(self):
        for rec in self:
            rec.pf_number = rec.epf_number

    def _inverse_pf_number(self):
        for rec in self:
            rec.epf_number = rec.pf_number

    probation_period = fields.Selection(
        [
            ('yes', 'Yes'),
            ('no', 'No'),
        ],
        string="Probation Period",
        default='no'
    )
    trainee_category = fields.Selection(
        [
            ('yes', 'Yes'),
            ('no', 'No'),
        ],
        string="Trainee Category",
        default='no'
    )
    onsite_offshore = fields.Selection(
        [
            ('onsite', 'Onsite'),
            ('offshore', 'Offshore'),
        ],
        string="Onsite/Offshore"
    )
    company_code = fields.Char(string="Company Code")
    # Weekday work locations (optional). These link to hr.work.location records.
    monday_location_id = fields.Many2one('hr.work.location', string='Monday Location')
    tuesday_location_id = fields.Many2one('hr.work.location', string='Tuesday Location')
    wednesday_location_id = fields.Many2one('hr.work.location', string='Wednesday Location')
    thursday_location_id = fields.Many2one('hr.work.location', string='Thursday Location')
    friday_location_id = fields.Many2one('hr.work.location', string='Friday Location')
    saturday_location_id = fields.Many2one('hr.work.location', string='Saturday Location')
    sunday_location_id = fields.Many2one('hr.work.location', string='Sunday Location')
    employee_ctc = fields.Float(string="Employee Earning (Annual)")

    @api.constrains('l1_head_id', 'l2_head_id', 'l3_head_id', 'l4_head_id')
    def _check_level_heads(self):
        for employee in self:
            if employee in (employee.l1_head_id | employee.l2_head_id | employee.l3_head_id | employee.l4_head_id):
                raise ValidationError(_("%s cannot be their own L1-L4 Head.", employee.name))

    def _get_level_head(self, level):
        """Head of the employee at ``level`` (1 = L1 ... 4 = L4).

        When the level is not set, the next more senior level is used (L4 -> L3 -> L2 -> L1).
        """
        self.ensure_one()
        for current in range(level, 0, -1):
            head = self['l%s_head_id' % current]
            if head:
                return head
        return self.env['hr.employee']

    def get_employee_earning(self):
        for data in self:
            data.employee_ctc = (data.wage)*12

    def _compute_monthly_tds_new_regime(self, annual_ctc):
        return round(self._compute_annual_tax_new_regime(annual_ctc) / 12.0, 2)

    def _compute_annual_tax_new_regime(self, annual_ctc):

        if not annual_ctc:
            return 0.0

        STANDARD_DEDUCTION = 75000.0

        # Calculate taxable income
        taxable_income = max(annual_ctc - STANDARD_DEDUCTION, 0.0)

        # Section 87A Rebate: No tax if taxable income is up to ₹12,00,000
        if taxable_income <= 1200000:
            return 0.0

        # New Tax Regime Slabs (FY 2025-26)
        slabs = [
            (400000, 0.00),
            (800000, 0.05),
            (1200000, 0.10),
            (1600000, 0.15),
            (2000000, 0.20),
            (2400000, 0.25),
            (float("inf"), 0.30),
        ]

        tax = 0.0
        previous_limit = 0.0

        # Calculate tax based on slabs
        for limit, rate in slabs:
            if taxable_income > previous_limit:
                taxable_amount = min(taxable_income, limit) - previous_limit
                tax += taxable_amount * rate
                previous_limit = limit
            else:
                break

        # Section 87A marginal relief: the tax cannot exceed the income above ₹12,00,000
        tax = min(tax, taxable_income - 1200000)

        # Apply surcharge if applicable
        surcharge = 0.0
        if taxable_income > 50000000:  # Above ₹5 Cr
            surcharge = tax * 0.37
        elif taxable_income > 20000000:  # Above ₹2 Cr
            surcharge = tax * 0.25
        elif taxable_income > 10000000:  # Above ₹1 Cr
            surcharge = tax * 0.15
        elif taxable_income > 5000000:  # Above ₹50 Lakh
            surcharge = tax * 0.10

        tax += surcharge

        # Apply Health & Education Cess (4%)
        tax *= 1.04

        return round(tax, 2)

    def action_calculate_l10n_in_tds_new_regime(self):
        self.get_employee_earning()
        for emp in self:
            emp.l10n_in_tds = emp._compute_monthly_tds_new_regime(emp.employee_ctc)


    meeting_qty = fields.Integer()
    meeting_rate = fields.Float()

    script_qty = fields.Integer()
    script_rate = fields.Float()

    video_qty = fields.Integer()
    video_rate = fields.Float()

    total_amount = fields.Float(
        compute="_compute_total",
        store=True,
    )
    template_company_id = fields.Many2one(
        'res.company',
    )
    month_year = fields.Date(string="Release Month & Year")

    @api.depends(
        'meeting_qty','meeting_rate',
        'script_qty','script_rate',
        'video_qty','video_rate'
    )
    def _compute_total(self):
        for rec in self:
            rec.total_amount = (
                rec.meeting_qty * rec.meeting_rate
                + rec.script_qty * rec.script_rate
                + rec.video_qty * rec.video_rate
            )
    def action_download_contract_payslip(self):
        return self.env.ref(
            'bxi_hr_employee.action_contract_payslip_report'
        ).report_action(self)

    @api.depends('bank_account_ids', 'bank_account_ids.acc_number', 'bank_account_ids.bank_id.name', 'bank_account_ids.bank_id.bic')
    def _compute_bank_details(self):
        for rec in self:
            bank_account = rec.bank_account_ids.filtered(lambda a: a.acc_number)[:1]
            if bank_account:
                rec.bank_account_number = bank_account.acc_number
                rec.bank_name = bank_account.bank_id.name if bank_account.bank_id else False
                rec.bank_ifsc = bank_account.bank_id.bic if bank_account.bank_id else False
            else:
                rec.bank_account_number = False
                rec.bank_name = False
                rec.bank_ifsc = False

    def _inverse_bank_details(self):
        for rec in self:
            if not rec.bank_account_number:
                continue

            partner = rec.work_contact_id or rec.user_id.partner_id
            if not partner:
                partner = self.env['res.partner'].sudo().create({
                    'name': rec.name,
                    'email': rec.work_email or rec.private_email or '',
                    'phone': rec.work_phone or rec.private_phone or '',
                })
                rec.work_contact_id = partner.id

            bank = False
            if rec.bank_name:
                domain = [('name', '=ilike', rec.bank_name)]
                if rec.bank_ifsc:
                    domain = [
                        '|',
                        ('name', '=ilike', rec.bank_name),
                        ('bic', '=ilike', rec.bank_ifsc),
                    ]

                bank = self.env['res.bank'].sudo().search(
                    domain,
                    limit=1
                )

                if not bank:
                    bank = self.env['res.bank'].sudo().create({
                        'name': rec.bank_name,
                        'bic': rec.bank_ifsc or '',
                    })

                elif rec.bank_ifsc and not bank.bic:
                    bank.sudo().write({
                        'bic': rec.bank_ifsc,
                    })

            # Find existing bank account for this employee's partner
            bank_account = self.env['res.partner.bank'].sudo().search([
                ('partner_id', '=', partner.id),
                ('acc_number', '=', rec.bank_account_number),
            ], limit=1)

            # If no existing account, create one
            if not bank_account:
                vals = {
                    'partner_id': partner.id,
                    'acc_number': rec.bank_account_number,
                }
                if bank:
                    vals['bank_id'] = bank.id
                bank_account = self.env['res.partner.bank'].sudo().create(vals)
            else:
                # Update existing account
                vals = {
                    'acc_number': rec.bank_account_number,
                }

                if bank:
                    vals['bank_id'] = bank.id

                bank_account.sudo().write(vals)

            # Make sure employee is linked to the bank account
            if bank_account not in rec.bank_account_ids:
                rec.sudo().write({
                    'bank_account_ids': [(4, bank_account.id)]
                }) 

    portal_token = fields.Char(copy=False)
    portal_token_expiry = fields.Datetime(copy=False)
    portal_otp = fields.Char(copy=False)
    portal_otp_expiry = fields.Datetime(copy=False)
    portal_otp_verified = fields.Boolean(default=False)
    portal_password = fields.Char(copy=False)

    def _generate_registration_token(self):
        self.ensure_one()
        token = secrets.token_urlsafe(32)
        self.write({
            "portal_token": token,
            "portal_token_expiry": fields.Datetime.now() + timedelta(hours=24),
            "portal_otp": False,
            "portal_otp_expiry": False,
            "portal_otp_verified": False,
        })
        return token
    
    def action_send_registration_link(self):
        self.ensure_one()
        if self.active:
            raise UserError(_("Portal access is only available for archived employees."))
        if not self.private_email:
            raise UserError(_("Personal email is not configured."))
        token = self._generate_registration_token()
        base_url = "https://alumni.bxiventures.com/verify-email"
        registration_link = f"{base_url}?token={token}"
        self.env["mail.mail"].sudo().create({
            "subject": "Complete Your Employee Alumni Portal Registration",
            "email_to": self.private_email,
            "email_from": "hrsupport@bxitech.com",
            "body_html": f"""
                <p>Dear {self.name},</p>
                <p>
                    We are pleased to invite you to register for the
                    <strong>BXI Employee Alumni Portal</strong>.
                </p>
                <p>
                    The portal will allow you to securely access your
                    employee-related documents and other relevant information.
                </p>
                <p>
                    To complete your registration, please click the button below:
                </p>
                <p>
                    <a href="{registration_link}"
                    style="
                        background-color:#875A7B;
                        color:#ffffff;
                        padding:10px 20px;
                        text-decoration:none;
                        border-radius:5px;
                        display:inline-block;
                        font-weight:bold;
                    ">
                        Verify &amp; Complete Registration
                    </a>
                </p>
                <p>
                    <strong>Employee Details:</strong>
                </p>
                <p>
                    Employee Code: {self.employee_code}<br/>
                    Employee Name: {self.name}<br/>
                    Registered Email: {self.private_email}
                </p>
                <p>
                    <strong>Registration Token:</strong> {token}
                </p>
                <p>
                    Please keep this token secure and do not share it with anyone.
                </p>
                <p>
                    This registration link is valid for <strong>24 hours</strong>.
                    If the link expires, please contact the HR Support team
                    for assistance.
                </p>
                <p>
                    If you did not expect to receive this email, please ignore it
                    or contact HR Support.
                </p>
                <p>
                    Regards,<br/>
                    <strong>HR Support Team</strong><br/>
                    BXI Technology
                </p>
            """,
        }).send()
        return True
    
    def _portal_login(self, email, password):
        employee = self.search([
            ("private_email", "=", email)
        ], limit=1)
        if not employee:
            return False
        if employee.portal_password != password:
            return False
        return employee

    def action_(self):
        self.ensure_one()
        appraisal = self.appraisal_id.sudo()
        employee = appraisal.employee_id.sudo()
        if not employee.work_email:
            raise UserError(_("The selected employee does not have a work email address."))

        if not appraisal.template_company_id:
            raise UserError(_("Please Selected The Template Company"))

        letter_type = appraisal.letter_type
        report_xmlid = False
        letter_name = ""

        if letter_type == 'bonus_letter':
            report_xmlid = 'bxi_hr_performance_bonus.action_report_employee_bonus_letter'
            letter_name = "Bonus_Letter"
        elif letter_type == 'appraisal_promotion_letter':
            report_xmlid = 'bxi_hr_performance_bonus.action_report_appraisal_letter'
            letter_name = "Appraisal_and_Promotion_Letter"
        elif letter_type == 'appraisal_letter':
            report_xmlid = 'bxi_hr_performance_bonus.action_report_appraisal_letter'
            letter_name = "Appraisal_Letter"
        elif letter_type == 'promotion_letter':
            report_xmlid = 'bxi_hr_performance_bonus.action_report_promotion_letter'
            letter_name = "Promotion_Letter"

        if not report_xmlid:
            raise UserError(_("No report configured for this letter type."))

        try:
            report = self.env.ref(report_xmlid)
        except ValueError:
            raise UserError(_("Report Not Found."))

        pdf_content, dummy = report.sudo()._render_qweb_pdf(report_xmlid, res_ids=[appraisal.id])

        attachment = self.env['ir.attachment'].sudo().create({
            'name': f"{letter_name}_{employee.name}.pdf",
            'type': 'binary',
            'datas': base64.b64encode(pdf_content),
            'res_model': 'hr.employee.appraisal',
            'res_id': appraisal.id,
            'mimetype': 'application/pdf'
        })

    # Document section

    adhar_card_front = fields.Many2many(
        'ir.attachment',
        'hr_employee_adhar_card_proof_rel',
        'employee_id',
        'attachment_id',
        string="Aadhar Card Front"
    )
    adhar_card_back = fields.Many2many(
            'ir.attachment',
            'hr_employee_adhar_card_back_rel',
            'employee_id',
            'attachment_id',
            string="Aadhar Card Back"
    )
    pan_number_proof = fields.Many2many(
        'ir.attachment',
        'hr_employee_pan_number_proof_rel',
        'employee_id',
        'attachment_id',
        string="PAN Card Proof"
    )
    doc_10th_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_doc_10th_rel',
        'employee_id',
        'attachment_id',
        string="10th Marksheet"
    )
    doc_12th_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_doc_12th_rel',
        'employee_id',
        'attachment_id',
        string="12th Marksheet"
    )
    doc_graduation_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_doc_grad_rel',
        'employee_id',
        'attachment_id',
        string="Graduation Certificate"
    )
    doc_master_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_doc_master_rel',
        'employee_id',
        'attachment_id',
        string="Master Degree Certificate"
    )
    any_certificate = fields.Many2many(
        'ir.attachment',
        'hr_employee_any_certificate_rel',
        'employee_id',
        'attachment_id',
        string="Any certificate(if any)"
    )
    photograph = fields.Many2many(
        'ir.attachment',
        'hr_employee_photo_rel',
        'employee_id',
        'attachment_id',
        string="Photograph"
    )
    experience_ids = fields.One2many(
            'hr.experience.employee',
            'employee_id',
            string="Experience"
        )

    data_privacy_doc = fields.Many2many(
        'ir.attachment',
        'hr_employee_data_privacy_rel',
        'employee_id',
        'attachment_id',
        string="Data Privacy Document"
    )
    data_security_doc = fields.Many2many(
        'ir.attachment',
        'hr_employee_data_security_rel',
        'employee_id',
        'attachment_id',
        string="Data Security Document"
    ) 
    passport_doc = fields.Many2many(
        'ir.attachment',
        'hr_employee_passport_rel',
        'employee_id',
        'attachment_id',
        string="Passport Document"
    )   
    passport_number = fields.Char(
            string='Passport Number'
        ) 
    current_address = fields.Char(
        string="Employee Current Address",
    )
    rent_agreement=fields.Many2many(
        'ir.attachment',
        'hr_employee_aggrement_rel',
        'employee_id',
        'attachment_id',
        string="Rent Agreement Document/Electricity Bill"
    )  
    landlord_name = fields.Char(string="Landlord Name")
    landlord_number = fields.Char(string="Landlord Number")

    def action_send_data_privacy_doc(self):
        self.ensure_one()
        if not self.work_email:
            raise UserError(_("Employee work email is missing."))
        base_url = "https://careers.bxiventures.com/data-privancy/"
        url = f"{base_url}?CJM_hired=1&odoo_id={self.id}"
        report = self.env.ref("bxi_hr_employee.action_report_data_privacy_letter")
        pdf_content, _ = report._render_qweb_pdf(
            report.report_name,
            res_ids=[self.id],
        )
        attachment = self.env["ir.attachment"].sudo().create({
            "name": f"Data_Privacy_Letter_{self.name}.pdf",
            "type": "binary",
            "datas": base64.b64encode(pdf_content),
            "mimetype": "application/pdf",
            "res_model": self._name,
            "res_id": self.id,
        })

        body = f"""
            <p>Dear <strong>{self.name}</strong>,</p>
            <p>
                Welcome to <strong>BXI Technology Pvt. Ltd.</strong>
            </p>
            <p>
                Please complete your <strong>Data Privacy Document Submission</strong>
                by clicking the link below:
            </p>
            <p style="margin:15px 0;">
                <a href="{url}">{url}</a>
            </p>
            <p>
                Kindly upload all the required documents and submit the form at your earliest convenience.
            </p>
            <p>
                Please find attached your
                <strong>Data Privacy Acknowledgement Letter</strong>
                for your reference.
            </p>
            <br/>
            <p>
                If you have any questions or face any issues while submitting the documents,
                please contact the HR Team.
            </p>
            <br/>
            <p>
                Regards,<br/>
                <strong>HR Team</strong><br/>
                BXI Technology Pvt. Ltd.
            </p>
        """

        mail_server = self.env["ir.mail_server"].sudo().search([
            ("smtp_user", "=", "hrsupport@bxitech.com")
        ], limit=1)
        mail = self.env["mail.mail"].sudo().create({
            "subject": "Data Privacy Document Submission",
            "email_to": self.work_email,
            "email_from": "HR Support <hrsupport@bxitech.com>",
            "body_html": body,
            "mail_server_id": mail_server.id,
            "attachment_ids": [(4, attachment.id)],
            "auto_delete": False,
        })
        mail.send()
        self.message_post(
            subject="Data Privacy Document Submission",
            body=body,
            attachment_ids=[attachment.id],
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        return True
    
    def action_send_employee_doc(self):
        self.ensure_one()
        if not self.work_email:
            raise UserError(_("Employee work email is missing."))
        base_url = "https://careers.bxiventures.com/current-employe-hire-form/"
        url = f"{base_url}?CJM_hired=1&odoo_id={self.id}"
        body = f"""
            <p>Dear {self.name},</p>
            <p>Please complete your employee document submission by clicking the link below:</p>
            <p>
                <a href="{url}">{url}</a>
            </p>
            <p>Please upload all the required documents and submit the form.</p>
            <br/>
            <p>Regards,<br/>HR Team</p>
        """

        mail_server = self.env["ir.mail_server"].sudo().search(
            [("smtp_user", "=", "hrsupport@bxitech.com")],
            limit=1,
        )
        if not mail_server:
            raise UserError(_("SMTP server for hrsupport@bxitech.com was not found."))
        mail = self.env["mail.mail"].sudo().create({
            "subject": "Employee Document Submission",
            "email_from": "HR Support <hrsupport@bxitech.com>",
            "email_to": self.work_email,
            "body_html": body,
            "mail_server_id": mail_server.id,
            "auto_delete": False,
        })
        mail.send()
        self.message_post(
            subject="Employee Document Submission",
            body=f"""
                <p><strong>Email sent to:</strong> {self.work_email}</p>
                <hr/>
                {body}
            """,
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        return True

    fnf_status = fields.Selection(
        [
            ("pending_clearance", "Pending Clearance"),
            ("completed", "Completed"),
        ],
        string="F&F Status",
    )
    hr_clearance = fields.Selection(
        [
            ("yes", "Yes"),
            ("no", "No"),
        ],
        string="HR Clearance",
    )

    hr_clearance_reason = fields.Selection(
        [
            ("notice_period_served", "Notice Period Served"),
            ("notice_period_not_served", "Notice Period Not Served"),
            ("hr_formalities", "HR Formalities Pending"),
            ("exit_interview", "Exit Interview Pending"),
            ("document_pending", "Document Submission Pending"),
            ("other", "Other"),
        ],
        string="HR Clearance Details",
    )

    rm_clearance = fields.Selection(
        [
            ("yes", "Yes"),
            ("no", "No"),
        ],
        string="RM Clearance",
    )

    rm_clearance_reason = fields.Selection(
        [
            ("task_handover_pending", "Task Handover Pending"),
            ("knowledge_transfer_pending", "Knowledge Transfer Pending"),
            ("project_handover_pending", "Project Handover Pending"),
            ("rm_approval_pending", "RM Approval Pending"),
            ("other", "Other"),
        ],
        string="RM Clearance Details",
    )

    it_clearance = fields.Selection(
        [
            ("yes", "Yes"),
            ("no", "No"),
        ],
        string="Internal IT Clearance",
    )

    it_clearance_reason = fields.Selection(
        [
            ("assets_collected", "Company Assets Collected"),
            ("assets_pending", "Company Assets Pending"),
            ("laptop_pending", "Laptop / System Pending"),
            ("access_revocation_pending", "Access Revocation Pending"),
            ("other", "Other"),
        ],
        string="IT Clearance Details",
    )

    finance_clearance = fields.Selection(
        [
            ("yes", "Yes"),
            ("no", "No"),
        ],
        string="Finance Clearance",
    )

    finance_clearance_reason = fields.Selection(
        [
            ("verification_pending", "Verification Pending"),
            ("outstanding_dues", "Outstanding Dues Pending"),
            ("advance_settlement", "Advance Settlement Pending"),
            ("expense_pending", "Expense / Reimbursement Pending"),
            ("other", "Other"),
        ],
        string="Finance Clearance Details",
    )
    @api.onchange("fnf_status")
    def _onchange_fnf_status(self):
        if self.fnf_status == "completed":
            self.hr_clearance = "yes"
            self.rm_clearance = "yes"
            self.it_clearance = "yes"
            self.finance_clearance = "yes"

    hr_clearance_status = fields.Char(
        string="HR Status",
        compute="_compute_clearance_status",
    )

    rm_clearance_status = fields.Char(
        string="RM Status",
        compute="_compute_clearance_status",
    )

    it_clearance_status = fields.Char(
        string="IT Status",
        compute="_compute_clearance_status",
    )

    finance_clearance_status = fields.Char(
        string="Finance Status",
        compute="_compute_clearance_status",
    )
    expected_clearance = fields.Date(string ="Expected F&F Completion Date")
    employee_clearance = fields.Boolean(string="Employee Clearance", default=False)
    employee_clearance_description = fields.Text(string="Employee Clearance Remarks")

    @api.depends(
        "hr_clearance",
        "rm_clearance",
        "it_clearance",
        "finance_clearance",
    )
    def _compute_clearance_status(self):
        for employee in self:
            employee.hr_clearance_status = (
                "Completed"
                if employee.hr_clearance == "yes"
                else "Action Required"
                if employee.hr_clearance == "no"
                else ""
            )

            employee.rm_clearance_status = (
                "Completed"
                if employee.rm_clearance == "yes"
                else "Action Required"
                if employee.rm_clearance == "no"
                else ""
            )

            employee.it_clearance_status = (
                "Completed"
                if employee.it_clearance == "yes"
                else "Action Required"
                if employee.it_clearance == "no"
                else ""
            )

            employee.finance_clearance_status = (
                "Completed"
                if employee.finance_clearance == "yes"
                else "Pending"
                if employee.finance_clearance == "no"
                else ""
            )

class HrApplicantExperience(models.Model):
    _name = 'hr.experience.employee'
    _description = 'Applicant Experience'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        ondelete='cascade'
    )
    company_name = fields.Char(
        string='Company Name'
    )
    bank_statement_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_bank_stmt_rel',
        'employee_id',
        'attachment_id',
        string="Bank Statement"
    )
    salary_slip_id = fields.Many2many(
        'ir.attachment',
        'hr_employee_salary_slip_rel',
        'employee_id',
        'attachment_id',
        string="Last 3 Month Salary Slip"
    )
    years = fields.Float(
        string="Years"
    )
    experience_certificate = fields.Many2many(
        'ir.attachment',
        'hr_employee_experience_certificate_rel',
        'employee_id',
        'attachment_id',
        string="Experience Letter"
    )

    joining_letter = fields.Many2many(
        'ir.attachment',
        'hr_employee_joining_letter_rel',
        'employee_id',
        'attachment_id',
        string="Offer/Joining Letter"
    )

    relieving_letter = fields.Many2many(
        'ir.attachment',
        'hr_employee_relieving_letter_rel',
        'employee_id',
        'attachment_id',
        string="Relieving Letter"
    )

    other_certificate = fields.Many2many(
        'ir.attachment',
        'hr_employee_apprsail_letter_rel',
        'employee_id',
        'attachment_id',
        string="Appraisal Letter"
    )


class HrEmployeePublic(models.Model):
    _inherit = 'hr.employee.public'

    currency_id = fields.Many2one('res.currency', related='employee_id.currency_id')
    employee_code = fields.Char(related='employee_id.employee_code')
    pa_name = fields.Char(related='employee_id.pa_name')
    psa = fields.Char(related='employee_id.psa')
    disp = fields.Char(related='employee_id.disp')
    role_band = fields.Char(related='employee_id.role_band')
    aadhar_card = fields.Char(related='employee_id.aadhar_card')
    emp_category = fields.Char(related='employee_id.emp_category')
    emp_skill_category = fields.Char(related='employee_id.emp_skill_category')
    manager_emp_code = fields.Char(related='employee_id.manager_emp_code')
    medical_insurance_no = fields.Char(related='employee_id.medical_insurance_no')
    bank_ifsc = fields.Char(related='employee_id.bank_ifsc')
    bank_document = fields.Binary(related='employee_id.bank_document')
    bank_account_number = fields.Char(related='employee_id.bank_account_number')
    bank_name = fields.Char(related='employee_id.bank_name')
    nps_contribution = fields.Monetary(related='employee_id.nps_contribution', currency_field='currency_id')
    l10n_in_pan = fields.Char(related='employee_id.l10n_in_pan')
    l10n_in_uan = fields.Char(related='employee_id.l10n_in_uan')
    epf_number = fields.Char(related='employee_id.epf_number')
    pf_number = fields.Char(related='employee_id.pf_number')
    l10n_in_esic_number = fields.Char(related='employee_id.l10n_in_esic_number')
    emp_date_of_joining = fields.Date(related='employee_id.emp_date_of_joining')
    sex = fields.Selection(related='employee_id.sex')
    l10n_in_basic_salary_amount = fields.Monetary(related='employee_id.l10n_in_basic_salary_amount', currency_field='currency_id')
    l10n_in_hra = fields.Monetary(related='employee_id.l10n_in_hra', currency_field='currency_id')
    l10n_in_fixed_allowance = fields.Monetary(related='employee_id.l10n_in_fixed_allowance', currency_field='currency_id')
    l10n_in_pf_employer_amount = fields.Monetary(related='employee_id.l10n_in_pf_employer_amount', currency_field='currency_id')
    l10n_in_tds = fields.Monetary(related='employee_id.l10n_in_tds', currency_field='currency_id')
    probation_period = fields.Selection(related='employee_id.probation_period')
    trainee_category = fields.Selection(related='employee_id.trainee_category')
    onsite_offshore = fields.Selection(related='employee_id.onsite_offshore')
    company_code = fields.Char(related='employee_id.company_code')
    employee_ctc = fields.Float(related='employee_id.employee_ctc')
    meeting_qty = fields.Integer(related='employee_id.meeting_qty')
    meeting_rate = fields.Float(related='employee_id.meeting_rate')
    script_qty = fields.Integer(related='employee_id.script_qty')
    script_rate = fields.Float(related='employee_id.script_rate')
    video_qty = fields.Integer(related='employee_id.video_qty')
    video_rate = fields.Float(related='employee_id.video_rate')
    total_amount = fields.Float(related='employee_id.total_amount')
    template_company_id = fields.Many2one(related='employee_id.template_company_id')
    month_year = fields.Date(related='employee_id.month_year')
    # employee_location_id = fields.Many2one('stock.location', string='Location', readonly=True)
    struct_id = fields.Many2one('hr.payroll.structure', string='Salary Structure', readonly=True)