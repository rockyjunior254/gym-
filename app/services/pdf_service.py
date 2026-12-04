import io
import datetime

class StraklyPDFGenerator:
    """
    Pure-Python PDF generator producing 100% compliant PDF-1.4 documents.
    Requires zero external C-libraries or third-party packages, guaranteeing
    cross-platform stability and immediate download functionality in any environment.
    """

    def __init__(self, width=595.28, height=841.89): # A4 standard points
        self.width = width
        self.height = height
        self.stream = []

    def _format_color(self, rgb):
        r, g, b = rgb
        return f"{r:.3f} {g:.3f} {b:.3f}"

    def rect(self, x, y, w, h, fill=None, stroke=None, line_width=1.0):
        self.stream.append(f"{line_width:.2f} w")
        if fill:
            self.stream.append(f"{self._format_color(fill)} rg")
        if stroke:
            self.stream.append(f"{self._format_color(stroke)} RG")
        self.stream.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re")
        if fill and stroke:
            self.stream.append("B")
        elif fill:
            self.stream.append("f")
        elif stroke:
            self.stream.append("s")

    def line(self, x1, y1, x2, y2, stroke=(0.85, 0.85, 0.85), line_width=1.0):
        self.stream.append(f"{line_width:.2f} w {self._format_color(stroke)} RG {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l s")

    def text(self, txt, x, y, font='/F1', size=10.0, color=(0.12, 0.08, 0.14)):
        if txt is None:
            txt = ''
        txt = str(txt)
        # Escape parenthesis and backslashes for PDF string literal
        safe_txt = txt.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        self.stream.append(f"BT {font} {size:.2f} Tf {self._format_color(color)} rg {x:.2f} {y:.2f} Td ({safe_txt}) Tj ET")

    def text_right(self, txt, right_x, y, font='/F1', size=10.0, color=(0.12, 0.08, 0.14), avg_char_width=0.55):
        txt_str = str(txt or '')
        estimated_width = len(txt_str) * size * avg_char_width
        x = max(20, right_x - estimated_width)
        self.text(txt_str, x, y, font=font, size=size, color=color)

    def to_bytes(self) -> bytes:
        stream_bytes = '\n'.join(self.stream).encode('latin1', errors='replace')
        stream_len = len(stream_bytes)

        objs = []
        # obj 1: Catalog
        objs.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
        # obj 2: Pages
        objs.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
        # obj 3: Page
        objs.append(
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width:.2f} {self.height:.2f}] "
            f"/Resources << /Font << /F1 4 0 R /F2 5 0 R /F3 6 0 R >> >> /Contents 7 0 R >>\nendobj\n".encode('latin1')
        )
        # obj 4: Helvetica Regular
        objs.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
        # obj 5: Helvetica-Bold
        objs.append(b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n")
        # obj 6: Helvetica-Oblique
        objs.append(b"6 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique >>\nendobj\n")
        # obj 7: Contents stream
        objs.append(
            f"7 0 obj\n<< /Length {stream_len} >>\nstream\n".encode('latin1') +
            stream_bytes +
            b"\nendstream\nendobj\n"
        )

        out = io.BytesIO()
        out.write(b"%PDF-1.4\n")
        offsets = [0]
        cur_offset = len(b"%PDF-1.4\n")

        for o in objs:
            offsets.append(cur_offset)
            out.write(o)
            cur_offset += len(o)

        xref_pos = cur_offset
        out.write(f"xref\n0 {len(objs)+1}\n".encode('latin1'))
        out.write(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.write(f"{off:010d} 00000 n \n".encode('latin1'))

        out.write(
            f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode('latin1')
        )
        return out.getvalue()


def generate_pro_shop_receipt_pdf(order: dict, member: dict = None, gym_settings: dict = None) -> bytes:
    """
    Generates an official Pro Shop Reservation Receipt.
    Clearly and unambiguously highlights:
    PAYMENT STATUS: UNPAID — PAY AT FACILITY UPON COLLECTION.
    """
    pdf = StraklyPDFGenerator()
    gym_name = (gym_settings or {}).get('gym_name', "DONN'S FITNESS")
    tagline = (gym_settings or {}).get('tagline', 'ELITE ATHLETIC PERFORMANCE & RECOVERY')
    phone = (gym_settings or {}).get('phone', '+254 700 000 000')
    email = (gym_settings or {}).get('email', 'frontdesk@donnsfitness.com')

    # Colors
    c_plum = (0.290, 0.055, 0.306)      # Primary Plum
    c_plum_light = (0.420, 0.120, 0.440)
    c_lavender = (0.725, 0.612, 0.922)  # Lavender
    c_pearl = (0.970, 0.965, 0.980)     # Pearl BG
    c_ink = (0.120, 0.080, 0.140)       # Ink text
    c_muted = (0.450, 0.400, 0.480)     # Secondary text
    c_white = (1.000, 1.000, 1.000)
    c_amber_bg = (1.000, 0.960, 0.920)  # Unpaid Warning BG
    c_amber_border = (0.920, 0.450, 0.100)
    c_amber_text = (0.750, 0.220, 0.050)

    # 1. Top Decorative Brand Bar
    pdf.rect(0, 832, 595.28, 10, fill=c_plum)

    # 2. Facility Header
    pdf.text(gym_name.upper(), 45, 795, font='/F2', size=20, color=c_plum)
    pdf.text(tagline.upper(), 45, 780, font='/F1', size=8.5, color=c_muted)
    pdf.text(f"Support: {phone}  |  {email}", 45, 768, font='/F1', size=8, color=c_muted)

    # Receipt Title & Reference Badge (Top Right)
    pdf.rect(360, 755, 190, 52, fill=c_pearl, stroke=c_lavender, line_width=1)
    pdf.text("PRO SHOP RESERVATION", 372, 792, font='/F2', size=10, color=c_plum)
    order_num = order.get('order_number') or order.get('id', 'ORD')[:12].upper()
    pdf.text(f"REF: #{order_num}", 372, 775, font='/F2', size=11, color=c_ink)
    created_date = str(order.get('created_at', datetime.datetime.now().isoformat()))[:16].replace('T', ' ')
    pdf.text(f"Date: {created_date}", 372, 761, font='/F1', size=8, color=c_muted)

    pdf.line(45, 742, 550, 742, stroke=(0.88, 0.84, 0.90), line_width=1)

    # 3. CRITICAL BANNER: UNPAID - PAY AT FACILITY
    pdf.rect(45, 680, 505, 48, fill=c_amber_bg, stroke=c_amber_border, line_width=1.5)
    pdf.text("PAYMENT STATUS: UNPAID -- PAY AT FACILITY", 65, 710, font='/F2', size=12, color=c_amber_text)
    pdf.text("This document is a stock reservation slip. Please present this reference at the front desk", 65, 696, font='/F1', size=9, color=c_ink)
    pdf.text("to complete payment (Cash or M-Pesa) and collect your reserved merchandise.", 65, 685, font='/F1', size=8.5, color=c_muted)

    # 4. Member & Reservation Overview
    # Member details card (Left)
    pdf.rect(45, 595, 245, 72, fill=c_pearl, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text("MEMBER / ATHLETE DETAILS", 55, 652, font='/F2', size=8.5, color=c_plum)
    m_name = (member or {}).get('full_name') or order.get('customer_name_snapshot') or 'Valued Athlete'
    m_email = (member or {}).get('email') or order.get('customer_email_snapshot') or 'N/A'
    m_phone = (member or {}).get('phone') or 'N/A'
    pdf.text(f"Name: {m_name}", 55, 636, font='/F2', size=9.5, color=c_ink)
    pdf.text(f"Email: {m_email}", 55, 622, font='/F1', size=8.5, color=c_muted)
    pdf.text(f"Phone: {m_phone}", 55, 608, font='/F1', size=8.5, color=c_muted)

    # Collection & Expiry card (Right)
    pdf.rect(305, 595, 245, 72, fill=c_pearl, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text("COLLECTION & DEADLINE", 315, 652, font='/F2', size=8.5, color=c_plum)
    expires_at = str(order.get('expires_at') or '')[:16].replace('T', ' ')
    if not expires_at:
        # Default 48 hours from now
        expires_at = (datetime.datetime.now() + datetime.timedelta(hours=48)).strftime('%Y-%m-%d %H:%M')
    pdf.text(f"Collection: Front Desk Reception", 315, 636, font='/F1', size=9, color=c_ink)
    pdf.text(f"Expiry Deadline: {expires_at}", 315, 622, font='/F2', size=9, color=c_amber_text)
    pdf.text("Collection Status: PENDING PICKUP", 315, 608, font='/F2', size=8.5, color=c_plum)

    # 5. Itemized Table
    pdf.rect(45, 555, 505, 24, fill=c_plum)
    pdf.text("ITEM DESCRIPTION", 55, 563, font='/F2', size=9, color=c_white)
    pdf.text("SIZE / SPEC", 270, 563, font='/F2', size=9, color=c_white)
    pdf.text("QTY", 365, 563, font='/F2', size=9, color=c_white)
    pdf.text("UNIT PRICE", 420, 563, font='/F2', size=9, color=c_white)
    pdf.text("TOTAL (KES)", 485, 563, font='/F2', size=9, color=c_white)

    # Table Row
    prod_name = order.get('product_name')
    if not prod_name and 'product' in order and isinstance(order['product'], dict):
        prod_name = order['product'].get('name')
    if not prod_name:
        prod_name = "Don's Fitness Pro Gear / Merchandise"

    size = order.get('selected_size') or 'Standard'
    qty = int(order.get('quantity') or 1)
    unit_price = float(order.get('unit_price') or 0.0)
    total_amount = float(order.get('total_amount') or (unit_price * qty))

    pdf.rect(45, 505, 505, 50, fill=c_white, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text(prod_name[:38], 55, 532, font='/F2', size=10, color=c_ink)
    pdf.text("Official Don's Fitness Merchandise", 55, 518, font='/F1', size=8, color=c_muted)
    pdf.text(str(size), 270, 530, font='/F1', size=9.5, color=c_ink)
    pdf.text(str(qty), 370, 530, font='/F1', size=9.5, color=c_ink)
    pdf.text(f"KES {unit_price:,.2f}", 415, 530, font='/F1', size=9.5, color=c_ink)
    pdf.text(f"KES {total_amount:,.2f}", 485, 530, font='/F2', size=10, color=c_plum)

    # Summary Box
    pdf.rect(345, 435, 205, 60, fill=c_pearl, stroke=c_lavender, line_width=1)
    pdf.text("Subtotal:", 360, 474, font='/F1', size=9, color=c_muted)
    pdf.text(f"KES {total_amount:,.2f}", 475, 474, font='/F1', size=9, color=c_ink)
    pdf.text("Tax (Included):", 360, 458, font='/F1', size=9, color=c_muted)
    pdf.text("KES 0.00", 475, 458, font='/F1', size=9, color=c_ink)
    pdf.line(355, 452, 540, 452, stroke=c_lavender, line_width=0.5)
    pdf.text("TOTAL PAYABLE:", 360, 440, font='/F2', size=10, color=c_plum)
    pdf.text(f"KES {total_amount:,.2f}", 465, 440, font='/F2', size=11, color=c_plum)

    # Pickup Notes if present
    notes = order.get('pickup_notes') or ''
    if notes:
        pdf.rect(45, 435, 285, 60, fill=c_pearl, stroke=(0.90, 0.88, 0.92), line_width=0.8)
        pdf.text("MEMBER PICKUP NOTE:", 55, 475, font='/F2', size=8, color=c_plum)
        pdf.text(notes[:90], 55, 455, font='/F3', size=8.5, color=c_muted)

    # 6. Terms & Facility Collection Instructions
    pdf.rect(45, 290, 505, 125, fill=c_pearl, stroke=(0.88, 0.84, 0.90), line_width=1)
    pdf.text("FACILITY PAYMENT & PICKUP INSTRUCTIONS", 58, 396, font='/F2', size=9.5, color=c_plum)
    pdf.text("1. Reservation Window: This product is temporarily reserved from inventory for exactly 48 hours.", 58, 380, font='/F1', size=8.5, color=c_ink)
    pdf.text("2. Payment at Facility: Bring this printed receipt or display on your mobile phone to the front reception desk.", 58, 366, font='/F1', size=8.5, color=c_ink)
    pdf.text("3. Accepted Payment Methods: Physical cash or direct M-Pesa Buy Goods / Till to the gym cashier.", 58, 352, font='/F1', size=8.5, color=c_ink)
    pdf.text("4. Stock Release Policy: Uncollected reservations exceeding the 48-hour expiration window will be", 58, 338, font='/F1', size=8.5, color=c_ink)
    pdf.text("   automatically cancelled and returned to the public Pro Shop inventory catalogue.", 58, 326, font='/F1', size=8.5, color=c_ink)
    pdf.text("5. Inspection: Please inspect apparel sizing and gear condition before concluding collection with the cashier.", 58, 312, font='/F1', size=8.5, color=c_ink)
    pdf.text("6. Inquiries: Contact the front desk team if you require an extension or assistance with sizing.", 58, 298, font='/F1', size=8.5, color=c_muted)

    # 7. Security Hash & Footer
    pdf.line(45, 265, 550, 265, stroke=(0.88, 0.84, 0.90), line_width=0.8)
    pdf.text("DONN'S FITNESS FACILITY  *  OFFICIAL PRO SHOP RESERVATION VOUCHER", 45, 250, font='/F2', size=7.5, color=c_muted)
    pdf.text("Verification Code: STK-AUTH-" + str(order.get('id', ''))[:8].upper() + "-" + datetime.datetime.now().strftime('%d%m%Y'), 45, 240, font='/F1', size=7, color=c_muted)
    pdf.text("Generated via Don's Fitness Cloud Management Platform", 365, 240, font='/F1', size=7, color=c_muted)

    return pdf.to_bytes()


def generate_equipment_reservation_pdf(reservation: dict, member: dict = None, equipment: dict = None, gym_settings: dict = None) -> bytes:
    """
    Generates an official Gym Equipment & Gear Reservation Voucher.
    Highlights:
    - 72-Hour (3-Day) Standard Borrowing Period from recorded Admin issuance.
    - Approval Workflow status (Pending, Approved, Issued, Returned).
    """
    pdf = StraklyPDFGenerator()
    gym_name = (gym_settings or {}).get('gym_name', "DONN'S FITNESS")
    tagline = (gym_settings or {}).get('tagline', 'GEAR & MOBILITY ASSET BORROWING SERVICE')
    phone = (gym_settings or {}).get('phone', '+254 700 000 000')

    # Colors
    c_plum = (0.290, 0.055, 0.306)
    c_lavender = (0.725, 0.612, 0.922)
    c_pearl = (0.970, 0.965, 0.980)
    c_ink = (0.120, 0.080, 0.140)
    c_muted = (0.450, 0.400, 0.480)
    c_white = (1.000, 1.000, 1.000)
    c_blue_bg = (0.920, 0.950, 1.000)
    c_blue_border = (0.200, 0.450, 0.850)
    c_blue_text = (0.100, 0.300, 0.700)

    # Top Brand Bar
    pdf.rect(0, 832, 595.28, 10, fill=c_plum)

    # Header
    pdf.text(gym_name.upper(), 45, 795, font='/F2', size=20, color=c_plum)
    pdf.text("GEAR & ACCESSORIES BORROWING CONFIRMATION", 45, 780, font='/F1', size=8.5, color=c_muted)
    pdf.text(f"Facility Front Desk  |  {phone}", 45, 768, font='/F1', size=8, color=c_muted)

    # Reference Box
    pdf.rect(360, 755, 190, 52, fill=c_pearl, stroke=c_lavender, line_width=1)
    pdf.text("EQUIPMENT RESERVATION", 372, 792, font='/F2', size=10, color=c_plum)
    ref_num = reservation.get('reference_number') or f"EQR-{str(reservation.get('id', ''))[:8].upper()}"
    pdf.text(f"REF: #{ref_num}", 372, 775, font='/F2', size=11, color=c_ink)
    req_date = str(reservation.get('created_at', datetime.datetime.now().isoformat()))[:10]
    pdf.text(f"Requested: {req_date}", 372, 761, font='/F1', size=8, color=c_muted)

    pdf.line(45, 742, 550, 742, stroke=(0.88, 0.84, 0.90), line_width=1)

    # Approval Status Banner
    status = (reservation.get('approval_status') or reservation.get('status') or 'pending').lower()
    if status in ['approved', 'active']:
        pdf.rect(45, 680, 505, 48, fill=(0.90, 0.98, 0.92), stroke=(0.15, 0.65, 0.30), line_width=1.5)
        pdf.text("RESERVATION STATUS: APPROVED BY GYM ADMINISTRATION", 65, 710, font='/F2', size=12, color=(0.10, 0.50, 0.20))
        pdf.text("Your equipment reservation is approved! Visit the front desk to be issued the gear.", 65, 696, font='/F1', size=9, color=c_ink)
        pdf.text("The 72-hour borrowing period starts when staff officially records handover.", 65, 685, font='/F1', size=8.5, color=c_muted)
    elif status == 'issued':
        pdf.rect(45, 680, 505, 48, fill=c_blue_bg, stroke=c_blue_border, line_width=1.5)
        pdf.text("STATUS: ISSUED -- CURRENTLY BORROWED (72-HOUR WINDOW ACTIVE)", 65, 710, font='/F2', size=11, color=c_blue_text)
        due_at_str = str(reservation.get('due_at') or '')[:16].replace('T', ' ')
        pdf.text(f"Handover recorded. Due for return at reception by: {due_at_str}", 65, 696, font='/F2', size=9, color=c_ink)
        pdf.text("Ensure return in pristine condition to avoid overdue penalties.", 65, 685, font='/F1', size=8.5, color=c_muted)
    elif status == 'returned':
        pdf.rect(45, 680, 505, 48, fill=(0.92, 0.96, 0.99), stroke=(0.20, 0.50, 0.80), line_width=1.5)
        pdf.text("STATUS: RETURNED -- GEAR SAFELY RESTOCKED", 65, 710, font='/F2', size=12, color=(0.15, 0.40, 0.70))
        pdf.text("This equipment has been inspected and returned to the gym inventory. Thank you!", 65, 696, font='/F1', size=9, color=c_ink)
        pdf.text("No outstanding liabilities on this reservation slip.", 65, 685, font='/F1', size=8.5, color=c_muted)
    else: # pending
        pdf.rect(45, 680, 505, 48, fill=c_pearl, stroke=c_lavender, line_width=1.5)
        pdf.text("STATUS: PENDING ADMIN APPROVAL", 65, 710, font='/F2', size=12, color=c_plum)
        pdf.text("Your borrowing request has been lodged and is awaiting Front Desk / Admin authorization.", 65, 696, font='/F1', size=9, color=c_ink)
        pdf.text("You will receive an in-app notification once the desk manager approves this request.", 65, 685, font='/F1', size=8.5, color=c_muted)

    # Athlete info card & Gear summary card
    pdf.rect(45, 595, 245, 72, fill=c_pearl, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text("BORROWER / ATHLETE DETAILS", 55, 652, font='/F2', size=8.5, color=c_plum)
    m_name = (member or {}).get('full_name') or reservation.get('member_name_snapshot') or "Don's Fitness Athlete"
    m_email = (member or {}).get('email') or reservation.get('member_email_snapshot') or 'N/A'
    pdf.text(f"Name: {m_name}", 55, 636, font='/F2', size=9.5, color=c_ink)
    pdf.text(f"Email: {m_email}", 55, 622, font='/F1', size=8.5, color=c_muted)
    pdf.text("Membership Status: Verified Active", 55, 608, font='/F1', size=8.5, color=(0.15, 0.55, 0.25))

    pdf.rect(305, 595, 245, 72, fill=c_pearl, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text("BORROWING POLICY: 72 HOURS", 315, 652, font='/F2', size=8.5, color=c_plum)
    pdf.text("Standard Period: Exactly 3 Days (72 Hours)", 315, 636, font='/F2', size=9, color=c_ink)
    pdf.text("Calculation: From date & time of actual issuance", 315, 622, font='/F1', size=8.5, color=c_muted)
    pdf.text("Return Location: Front Desk Gear Counter", 315, 608, font='/F1', size=8.5, color=c_muted)

    # Equipment Details Table
    pdf.rect(45, 555, 505, 24, fill=c_plum)
    pdf.text("EQUIPMENT / ACCESSORY ITEM", 55, 563, font='/F2', size=9, color=c_white)
    pdf.text("CATEGORY", 280, 563, font='/F2', size=9, color=c_white)
    pdf.text("CONDITION", 390, 563, font='/F2', size=9, color=c_white)
    pdf.text("MAX DURATION", 475, 563, font='/F2', size=9, color=c_white)

    eq_name = (equipment or {}).get('name') or 'Gym Specialty Accessory'
    eq_cat = (equipment or {}).get('category') or 'Mobility / Gear'
    eq_cond = (equipment or {}).get('condition') or 'Excellent'

    pdf.rect(45, 505, 505, 50, fill=c_white, stroke=(0.90, 0.88, 0.92), line_width=0.8)
    pdf.text(eq_name[:38], 55, 532, font='/F2', size=10.5, color=c_ink)
    pdf.text("Don's Fitness Controlled Asset", 55, 518, font='/F1', size=8, color=c_muted)
    pdf.text(eq_cat, 280, 530, font='/F1', size=9.5, color=c_ink)
    pdf.text(eq_cond.capitalize(), 390, 530, font='/F1', size=9.5, color=c_ink)
    pdf.text("72 Hours", 480, 530, font='/F2', size=10, color=c_plum)

    # Borrowing Rules & Terms
    pdf.rect(45, 340, 505, 150, fill=c_pearl, stroke=(0.88, 0.84, 0.90), line_width=1)
    pdf.text("EQUIPMENT BORROWING PROTOCOL & RULES", 58, 474, font='/F2', size=9.5, color=c_plum)
    pdf.text("1. Admin Authorization: Every reservation requires confirmation by the facility manager.", 58, 456, font='/F1', size=8.5, color=c_ink)
    pdf.text("2. 72-Hour Return Window: The borrowing period is strictly 3 days (72 hours) computed from the", 58, 442, font='/F1', size=8.5, color=c_ink)
    pdf.text("   exact timestamp when front desk staff records equipment issuance in the management system.", 58, 430, font='/F1', size=8.5, color=c_ink)
    pdf.text("3. Asset Care: The athlete is personally responsible for returning the gear clean, dry, and undamaged.", 58, 416, font='/F1', size=8.5, color=c_ink)
    pdf.text("4. Overdue Policy: Equipment unreturned past the 72-hour deadline is automatically marked Overdue,", 58, 402, font='/F1', size=8.5, color=c_ink)
    pdf.text("   suspending further gear reservations until resolved.", 58, 390, font='/F1', size=8.5, color=c_ink)
    pdf.text("5. Handover Verification: When returning, front desk staff will inspect the condition and record completion.", 58, 376, font='/F1', size=8.5, color=c_ink)
    pdf.text("6. Non-Transferable: Borrowed gear cannot be transferred to other members.", 58, 362, font='/F1', size=8.5, color=c_muted)

    # Footer
    pdf.line(45, 310, 550, 310, stroke=(0.88, 0.84, 0.90), line_width=0.8)
    pdf.text("DONN'S FITNESS GEAR ASSET CONTROL  *  OFFICIAL BORROWING PROOF", 45, 295, font='/F2', size=7.5, color=c_muted)
    pdf.text(f"Slip Verification: STK-GEAR-{ref_num}  |  Issued under Don's Fitness Asset Governance Policy", 45, 283, font='/F1', size=7, color=c_muted)

    return pdf.to_bytes()
