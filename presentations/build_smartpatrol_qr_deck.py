#!/usr/bin/env python3
"""Build the CloudGen SmartPatrol QR checkpoint patrolling presentation."""

from __future__ import annotations

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGO = ROOT / "assets" / "smartpatrol-logo.png"
OUT = ROOT / "CloudGen_SmartPatrol_QR_Checkpoint_Patrolling.pptx"

# Brand palette drawn from CloudGen / SmartPatrol
NAVY = RGBColor(0x0D, 0x1C, 0x2E)
NAVY_MID = RGBColor(0x14, 0x36, 0x4A)
NAVY_DEEP = RGBColor(0x08, 0x14, 0x22)
TEAL = RGBColor(0x0C, 0x5C, 0x66)
TEAL_DEEP = RGBColor(0x0A, 0x45, 0x4D)
CYAN = RGBColor(0x9B, 0xE7, 0xEE)
GOLD = RGBColor(0xC4, 0xA3, 0x5A)
CREAM = RGBColor(0xF7, 0xF1, 0xE1)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
OFF = RGBColor(0xF4, 0xF7, 0xF8)
INK = RGBColor(0x1A, 0x27, 0x33)
MUTED = RGBColor(0x5A, 0x6A, 0x76)
LINE = RGBColor(0xD3, 0xDD, 0xE4)
CARD = RGBColor(0xFF, 0xFF, 0xFF)
BLUE = RGBColor(0x1D, 0x4E, 0x89)
BLUE_SOFT = RGBColor(0xE8, 0xF1, 0xFA)
TEAL_SOFT = RGBColor(0xE5, 0xF3, 0xF4)
AMBER = RGBColor(0xB4, 0x6B, 0x12)
AMBER_SOFT = RGBColor(0xFB, 0xF1, 0xE2)
GREEN = RGBColor(0x0F, 0x6B, 0x5C)
GREEN_SOFT = RGBColor(0xE6, 0xF4, 0xF0)
RED = RGBColor(0x9B, 0x2C, 0x2C)
RED_SOFT = RGBColor(0xFB, 0xEE, 0xEE)
SLATE = RGBColor(0x2C, 0x3E, 0x50)

FONT = "Calibri"
SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

COMPANY = "CloudGen Technologies"
ADDRESS = "No. 3/634, Kalvi Nagar North, Alampatti, Nagamalai Pudukottai, Madurai, Tamil Nadu, India"
MOBILE = "+91 82483 59796"
EMAILS = "sales@cloudgentechnologies.com  |  ravit@cloudgentechnologies.com"
WEBSITE = "https://www.cloudgentechnologies.com/"
TAGLINE = "SmartPatrol  |  AI-Powered Smart Patrol Solutions"
PILLARS = "Workforce Management  |  Security Operations  |  CCTV AI Analytics  |  Incident Management"


def set_run(run, text, size, color, bold=False, italic=False, font=FONT):
    run.text = text
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rPr, qn(tag))
        el.set("typeface", font)


def add_text(slide, l, t, w, h, text, size=14, color=INK, bold=False, italic=False,
             align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, font=FONT):
    box = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.02)
    tf.margin_bottom = Inches(0.02)
    try:
        tf._txBody.bodyPr.set("anchor", {MSO_ANCHOR.TOP: "t", MSO_ANCHOR.MIDDLE: "ctr", MSO_ANCHOR.BOTTOM: "b"}[anchor])
    except Exception:
        pass
    p = tf.paragraphs[0]
    p.alignment = align
    p.space_before = Pt(0)
    p.space_after = Pt(0)
    run = p.add_run()
    set_run(run, text, size, color, bold, italic, font)
    return box


def add_multiline(slide, l, t, w, h, lines, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    """lines: list of (text, size, color, bold, italic) or dicts."""
    box = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = Inches(0.06)
    tf.margin_right = Inches(0.06)
    tf.margin_top = Inches(0.04)
    tf.margin_bottom = Inches(0.04)
    anchor_map = {MSO_ANCHOR.TOP: "t", MSO_ANCHOR.MIDDLE: "ctr", MSO_ANCHOR.BOTTOM: "b"}
    tf._txBody.bodyPr.set("anchor", anchor_map.get(anchor, "t"))
    for i, line in enumerate(lines):
        text, size, color, bold = line[0], line[1], line[2], line[3]
        italic = line[4] if len(line) > 4 else False
        space_after = line[5] if len(line) > 5 else 0
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_before = Pt(0)
        p.space_after = Pt(space_after)
        run = p.add_run()
        set_run(run, text, size, color, bold, italic)
    return box


def shape_fill(shape, color, line=None, line_w=Pt(1)):
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = line_w


def add_rect(slide, l, t, w, h, fill, line=None, line_w=Pt(1)):
    sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(l), Inches(t), Inches(w), Inches(h))
    shape_fill(sh, fill, line, line_w)
    sh.shadow.inherit = False
    return sh


def add_round(slide, l, t, w, h, fill, line=None, line_w=Pt(1.25), adj=0.12):
    sh = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(l), Inches(t), Inches(w), Inches(h))
    shape_fill(sh, fill, line, line_w)
    try:
        sh.adjustments[0] = adj
    except Exception:
        pass
    sh.shadow.inherit = False
    return sh


def add_oval(slide, l, t, w, h, fill, line=None, line_w=Pt(1.25)):
    sh = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(l), Inches(t), Inches(w), Inches(h))
    shape_fill(sh, fill, line, line_w)
    sh.shadow.inherit = False
    return sh


def add_diamond(slide, l, t, w, h, fill, line=None, line_w=Pt(1.25)):
    sh = slide.shapes.add_shape(MSO_SHAPE.DIAMOND, Inches(l), Inches(t), Inches(w), Inches(h))
    shape_fill(sh, fill, line, line_w)
    sh.shadow.inherit = False
    return sh


def set_shape_text(shape, lines, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, margin=0.06):
    tf = shape.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = Inches(margin)
    tf.margin_right = Inches(margin)
    tf.margin_top = Inches(0.04)
    tf.margin_bottom = Inches(0.04)
    anchor_map = {MSO_ANCHOR.TOP: "t", MSO_ANCHOR.MIDDLE: "ctr", MSO_ANCHOR.BOTTOM: "b"}
    tf._txBody.bodyPr.set("anchor", anchor_map.get(anchor, "ctr"))
    for i, line in enumerate(lines):
        if isinstance(line, str):
            text, size, color, bold = line, 11, INK, False
        else:
            text, size, color, bold = line[0], line[1], line[2], line[3]
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        run = p.add_run()
        set_run(run, text, size, color, bold)


def add_arrow(slide, x1, y1, x2, y2, color=TEAL, width=Pt(1.5)):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    conn.line.color.rgb = color
    conn.line.width = width
    ln = conn.line._get_or_add_ln()
    tail = ln.find(qn("a:tailEnd"))
    if tail is None:
        tail = etree.SubElement(ln, qn("a:tailEnd"))
    tail.set("type", "triangle")
    tail.set("w", "med")
    tail.set("len", "med")
    return conn


def add_line(slide, x1, y1, x2, y2, color=TEAL, width=Pt(1.5)):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    conn.line.color.rgb = color
    conn.line.width = width
    return conn


def ortho_arrow(slide, x1, y1, x2, y2, color=TEAL, width=Pt(1.25), via_x=None):
    """Draw a right-angle connector with an arrowhead at the destination."""
    if abs(y1 - y2) < 0.02:
        return add_arrow(slide, x1, y1, x2, y2, color, width)
    if abs(x1 - x2) < 0.02:
        return add_arrow(slide, x1, y1, x2, y2, color, width)
    mid = via_x if via_x is not None else (x1 + x2) / 2
    add_line(slide, x1, y1, mid, y1, color, width)
    add_line(slide, mid, y1, mid, y2, color, width)
    return add_arrow(slide, mid, y2, x2, y2, color, width)


def blank(prs):
    layout = prs.slide_layouts[6]
    return prs.slides.add_slide(layout)


def add_logo(slide, l, t, size):
    if LOGO.exists():
        slide.shapes.add_picture(str(LOGO), Inches(l), Inches(t), Inches(size), Inches(size))


def footer_bar(slide, page, total, dark=False):
    if dark:
        add_rect(slide, 0, 7.22, 13.333, 0.28, NAVY_DEEP)
        add_text(slide, 0.28, 7.24, 10.4, 0.24,
                 f"{COMPANY}   ·   {WEBSITE}   ·   {MOBILE}",
                 10, CYAN, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE)
        add_text(slide, 11.4, 7.24, 1.65, 0.24, f"{page}  /  {total}",
                 10, CYAN, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
    else:
        add_rect(slide, 0, 7.22, 13.333, 0.28, NAVY)
        add_text(slide, 0.28, 7.24, 10.4, 0.24,
                 f"{COMPANY}   ·   SmartPatrol QR Checkpoint Scan Patrolling   ·   {WEBSITE}",
                 10, WHITE, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE)
        add_text(slide, 11.4, 7.24, 1.65, 0.24, f"{page}  /  {total}",
                 10, CYAN, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)


def content_header(slide, kicker, title, subtitle):
    add_rect(slide, 0, 0, 13.333, 7.5, OFF)
    add_rect(slide, 0, 0, 13.333, 1.08, NAVY)
    add_rect(slide, 0, 1.08, 13.333, 0.06, TEAL)
    add_logo(slide, 0.22, 0.16, 0.76)
    add_text(slide, 1.08, 0.12, 8.6, 0.24, kicker, 11, CYAN, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    add_text(slide, 1.08, 0.34, 9.4, 0.38, title, 24, WHITE, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    add_text(slide, 1.08, 0.72, 9.6, 0.28, subtitle, 12, RGBColor(0xC9, 0xD6, 0xDE), anchor=MSO_ANCHOR.MIDDLE)
    add_text(slide, 10.3, 0.18, 2.75, 0.28, "CLOUDGEN TECHNOLOGIES", 10, GOLD, bold=True,
             align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
    add_text(slide, 10.3, 0.46, 2.75, 0.24, "SMARTPATROL", 11, CYAN, bold=True,
             align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)


def card(slide, l, t, w, h, accent, title, body, title_size=14, body_size=12):
    add_round(slide, l, t, w, h, WHITE, LINE, Pt(1), adj=0.08)
    add_rect(slide, l, t, 0.08, h, accent)
    add_text(slide, l + 0.22, t + 0.12, w - 0.34, 0.32, title, title_size, NAVY, bold=True)
    add_text(slide, l + 0.22, t + 0.44, w - 0.34, h - 0.54, body, body_size, MUTED)


def build_intro(prs, total):
    s = blank(prs)
    add_rect(s, 0, 0, 13.333, 7.5, NAVY)
    add_rect(s, 0, 0, 0.16, 7.5, TEAL)
    add_rect(s, 0, 7.18, 13.333, 0.32, NAVY_DEEP)
    add_logo(s, 0.48, 0.28, 1.18)

    add_text(s, 1.82, 0.38, 8.4, 0.28, "CLOUDGEN TECHNOLOGIES", 13, GOLD, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 1.82, 0.68, 8.4, 0.26, TAGLINE, 13, CYAN, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 10.2, 0.42, 2.8, 0.28, "INTRODUCTION", 12, CYAN, bold=True, align=PP_ALIGN.RIGHT)

    add_text(s, 0.50, 1.70, 12.3, 0.34, "SMARTPATROL  ·  GUARD TOUR OPERATIONS", 13, CYAN, bold=True)
    add_text(s, 0.48, 2.04, 12.3, 0.70, "QR Code Checkpoint Scan Patrolling", 34, WHITE, bold=True)
    add_text(s, 0.50, 2.76, 12.2, 0.36,
             "A digital guard-tour workflow that proves every patrol round with time, identity and checkpoint evidence.",
             16, RGBColor(0xD5, 0xE2, 0xE8))

    add_round(s, 0.50, 3.28, 12.32, 1.28, NAVY_MID, None, adj=0.06)
    add_text(s, 0.70, 3.40, 11.95, 1.06,
             "SmartPatrol replaces paper tour books with QR checkpoint scans on the Guards mobile app. "
             "Guards log in with their own User ID, select shift and site, walk the assigned route and scan each checkpoint QR code. "
             "The system records who scanned, which checkpoint was visited, when the scan occurred, and any checklist or incident evidence. "
             "Supervisors and management then see live progress, missed scans, tickets and scheduled reports.",
             14, WHITE)

    items = [
        ("01", "Problem", "What fails when QR checkpoint patrol is absent"),
        ("02", "Benefits", "Why digital QR scan patrolling is required"),
        ("03", "Scheduled patrol", "Scan windows, missed checkpoints and dashboards"),
        ("04", "Incidents & SLA", "Tickets, evidence, response and resolution clocks"),
        ("05", "Unscheduled patrol", "Ad-hoc scans without predefined scan times"),
    ]
    x = 0.50
    for num, title, body in items:
        add_round(s, x, 4.76, 2.38, 1.28, RGBColor(0x10, 0x2A, 0x3C), None, adj=0.08)
        add_text(s, x + 0.12, 4.86, 2.14, 0.26, num, 12, GOLD, bold=True)
        add_text(s, x + 0.12, 5.12, 2.14, 0.30, title, 14, WHITE, bold=True)
        add_text(s, x + 0.12, 5.44, 2.14, 0.50, body, 11, RGBColor(0xC5, 0xD4, 0xDC))
        x += 2.50

    add_text(s, 0.50, 7.20, 10.4, 0.26, f"{ADDRESS}   ·   {MOBILE}", 10, CYAN, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 11.3, 7.20, 1.7, 0.26, f"1  /  {total}", 10, CYAN, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)


def build_problem(prs, total):
    s = blank(prs)
    content_header(
        s,
        "PROBLEM STATEMENT",
        "When QR checkpoint scan patrolling is not present",
        "Paper rounds and verbal reports cannot prove that a guard actually walked the site.",
    )
    footer_bar(s, 2, total)

    add_round(s, 0.32, 1.32, 12.70, 0.78, RED_SOFT, RGBColor(0xE4, 0xC8, 0xC8), Pt(1), adj=0.08)
    add_text(s, 0.50, 1.40, 12.35, 0.62,
             "Without QR checkpoint scanning, patrol completion depends on handwritten registers, radio calls and after-the-fact signatures. "
             "Missed checkpoints stay invisible until an incident, audit or client complaint. Management cannot reliably prove presence, timing or coverage.",
             14, RED)

    problems = [
        ("No proof of presence",
         "A paper tour book can be filled in later. There is no independent record that the guard reached the checkpoint."),
        ("Missed rounds stay hidden",
         "Skipped posts, late rounds and incomplete coverage are discovered only after a security gap or client escalation."),
        ("Weak audit trail",
         "Registers rarely capture exact time, guard identity, checkpoint sequence or supporting evidence in a searchable form."),
        ("Supervisor blind spots",
         "Operations teams chase status by phone or radio. Live visibility of who is on route, and what remains, is missing."),
        ("Incident response is delayed",
         "Issues found on patrol are often reported late, without photos, location context or a tracked owner and close-out."),
        ("Client and contract risk",
         "Agencies and facility teams struggle to demonstrate SLA compliance, shift coverage and patrol discipline during audits."),
        ("Manual reporting load",
         "Daily, weekly and monthly patrol summaries are compiled by hand, which is slow, inconsistent and easy to dispute."),
        ("Multi-site control is weak",
         "Without a common digital standard, each site follows its own notebook process and exceptions are hard to compare."),
    ]
    positions = []
    for i in range(8):
        col = i % 4
        row = i // 4
        positions.append((0.32 + col * 3.22, 2.28 + row * 2.32, 3.08, 2.18))
    for (title, body), (l, t, w, h) in zip(problems, positions):
        add_round(s, l, t, w, h, WHITE, LINE, Pt(1), adj=0.08)
        add_rect(s, l, t, w, 0.08, RED)
        add_text(s, l + 0.16, t + 0.22, w - 0.32, 0.50, title, 15, NAVY, bold=True)
        add_text(s, l + 0.16, t + 0.74, w - 0.32, 1.28, body, 13, MUTED)


def build_benefits(prs, total):
    s = blank(prs)
    content_header(
        s,
        "BUSINESS BENEFITS",
        "Benefits of QR code checkpoint scan patrolling",
        "Every scan creates a timestamped, guard-wise and checkpoint-wise record that supervisors can act on.",
    )
    footer_bar(s, 3, total)

    benefits = [
        ("01", "Proof of every round",
         "Each QR scan logs the guard, checkpoint, site and time, creating evidence that the patrol actually took place."),
        ("02", "Live patrol visibility",
         "Supervisors see scan progress on the web dashboard instead of waiting for radio updates or end-of-shift notes."),
        ("03", "Missed-scan alerts",
         "In scheduled mode, checkpoints not scanned inside the allowed window are marked MISSED and flagged for follow-up."),
        ("04", "Guided field workflow",
         "Guards use their own login, select shift, site and template, then complete checkpoint-linked checklists where configured."),
        ("05", "Incident capture on site",
         "Unexpected events become tickets with priority, photos, videos or voice notes, and a clear owner through close-out."),
        ("06", "SLA accountability",
         "Response and resolution clocks run by High, Medium and Low priority, with Met or Breached outcomes for management."),
        ("07", "Audit-ready reports",
         "Historical records can be reviewed checkpoint-wise, guard-wise and site-wise, then exported for clients and audits."),
        ("08", "Scheduled email reports",
         "Daily, weekly and monthly patrol and ticket reports are emailed automatically at the configured delivery time."),
    ]
    for i, (num, title, body) in enumerate(benefits):
        col = i % 4
        row = i // 4
        l = 0.32 + col * 3.22
        t = 1.34 + row * 2.82
        add_round(s, l, t, 3.08, 2.66, WHITE, LINE, Pt(1), adj=0.08)
        add_oval(s, l + 0.16, t + 0.18, 0.46, 0.46, TEAL)
        add_text(s, l + 0.16, t + 0.24, 0.46, 0.34, num, 11, WHITE, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        add_text(s, l + 0.72, t + 0.24, 2.20, 0.40, title, 14, NAVY, bold=True, anchor=MSO_ANCHOR.MIDDLE)
        add_text(s, l + 0.16, t + 0.82, 2.76, 1.66, body, 13, MUTED)


def flow_header(slide, kicker, title, subtitle, page, total):
    content_header(slide, kicker, title, subtitle)
    footer_bar(slide, page, total)


def lane_headers(slide, labels, colors):
    left = 0.28
    gap = 0.10
    width = (13.333 - 0.56 - 3 * gap) / 4
    y = 1.26
    h = 0.34
    xs = []
    for i, (label, color) in enumerate(zip(labels, colors)):
        x = left + i * (width + gap)
        xs.append(x)
        add_rect(slide, x, y, width, h, color)
        add_text(slide, x, y, width, h, label, 10, WHITE, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        add_rect(slide, x, y + h, width, 5.08, WHITE, LINE, Pt(0.75))
    return xs, width


def flow_box(slide, x, y, w, h, text, fill, line, size=10, bold=False, color=INK):
    sh = add_round(slide, x, y, w, h, fill, line, Pt(1.15), adj=0.14)
    lines = text.split("\n")
    set_shape_text(sh, [(ln, size, color, bold) for ln in lines], margin=0.05)
    return sh


def build_scheduled(prs, total):
    s = blank(prs)
    flow_header(
        s,
        "WORKFLOW  ·  01  /  SCHEDULED PATROL",
        "QR Code Checkpoint Scan Patrolling",
        "Scheduled patrol workflow  |  Mobile app actions, dynamic assignment and automated scan-window monitoring",
        4,
        total,
    )
    xs, cw = lane_headers(
        s,
        ["SECURITY GUARD  |  MOBILE APP", "SMARTPATROL  |  AUTOMATED SYSTEM",
         "SUPERVISION  |  EXCEPTIONS", "MANAGEMENT  |  WEB APP"],
        [BLUE, TEAL, AMBER, NAVY],
    )
    pad = 0.12
    bw = cw - 2 * pad
    mid = [x + cw / 2 for x in xs]
    right = [x + cw - pad for x in xs]
    left = [x + pad for x in xs]

    guard = [
        (1.74, 0.54, "Start patrol\nOpen SmartPatrol Mobile App", BLUE_SOFT, BLUE, True),
        (2.42, 0.54, "Log in using individual\nGuard User ID and password", WHITE, BLUE, False),
        (3.10, 0.58, "Select Shift, Site and\nCheckpoint Template from dropdowns", WHITE, BLUE, False),
        (4.40, 0.58, "Walk to the assigned checkpoint\nand scan its QR code", WHITE, BLUE, False),
        (5.10, 0.58, "Complete the checkpoint-linked\nchecklist (where configured)", WHITE, BLUE, False),
    ]
    for y, h, text, fill, line, bold in guard:
        flow_box(s, left[0], y, bw, h, text, fill, line, 10, bold)
    for y1, y2 in [(2.28, 2.42), (2.96, 3.10), (3.68, 4.40), (4.98, 5.10)]:
        add_arrow(s, mid[0], y1, mid[0], y2, BLUE, Pt(1.25))

    system = [
        (2.42, 0.54, "Validate login and load\nuser permissions / assigned sites"),
        (3.10, 0.58, "On template selection: auto-assign\nlinked checkpoints and checklists"),
        (3.80, 0.50, "Build scheduled scan plan\nfor each assigned checkpoint"),
        (4.40, 0.58, "Validate QR scan against checkpoint,\nshift and configured time window"),
        (5.10, 0.58, "Save scan, checklist answers,\ntime and evidence to patrol log"),
    ]
    for y, h, text in system:
        flow_box(s, left[1], y, bw, h, text, TEAL_SOFT, TEAL, 10)
    for y1, y2 in [(2.96, 3.10), (3.68, 3.80), (4.30, 4.40), (4.98, 5.10)]:
        add_arrow(s, mid[1], y1, mid[1], y2, TEAL, Pt(1.25))

    add_arrow(s, right[0], 2.69, left[1], 2.69, TEAL, Pt(1.2))
    add_arrow(s, right[0], 3.39, left[1], 3.39, TEAL, Pt(1.2))
    add_arrow(s, right[0], 4.69, left[1], 4.69, TEAL, Pt(1.2))
    add_arrow(s, right[0], 5.39, left[1], 5.39, TEAL, Pt(1.2))

    flow_box(s, left[2], 1.74, bw, 0.70,
             "Monitor scan window\n(±15 minutes by default;\nconfigurable in Settings)", AMBER_SOFT, AMBER, 10)
    diamond = add_diamond(s, xs[2] + 0.30, 2.58, cw - 0.60, 0.92, CREAM, AMBER, Pt(1.25))
    set_shape_text(diamond, [("Checkpoint scanned within", 10, INK, True),
                             ("allowed time window?", 10, INK, True)], margin=0.16)
    flow_box(s, left[2], 3.66, bw, 0.62,
             "If not scanned by the end of\nthe allowed window → mark MISSED", RED_SOFT, RED, 10, True, RED)
    flow_box(s, left[2], 4.44, bw, 0.62,
             "Notify / flag missed checkpoint\nfor supervisory follow-up", AMBER_SOFT, AMBER, 10)
    add_arrow(s, mid[2], 2.44, mid[2], 2.58, AMBER, Pt(1.25))
    add_arrow(s, mid[2], 3.50, mid[2], 3.66, RED, Pt(1.25))
    add_arrow(s, mid[2], 4.28, mid[2], 4.44, AMBER, Pt(1.25))
    add_text(s, mid[2] + 0.10, 3.48, 0.36, 0.18, "NO", 9, RED, bold=True)
    add_text(s, xs[2] + cw - 0.58, 2.78, 0.40, 0.18, "YES", 9, GREEN, bold=True)

    ortho_arrow(s, right[1], 5.39, left[2], 2.09, AMBER, Pt(1.2), via_x=xs[2] - 0.05)

    mgmt = [
        (2.73, 0.62, "Real-time patrol dashboard\n(scan progress / status)", BLUE_SOFT, BLUE),
        (3.51, 0.62, "Historical patrol records\n(checkpoint-wise / guard-wise)", BLUE_SOFT, BLUE),
        (4.44, 0.62, "Review missed scans,\nexceptions and compliance", AMBER_SOFT, AMBER),
        (5.22, 0.62, "Export / review daily, weekly\nand monthly patrol reports", GREEN_SOFT, GREEN),
    ]
    for y, h, text, fill, line in mgmt:
        flow_box(s, left[3], y, bw, h, text, fill, line, 10)
    for y1, y2 in [(3.35, 3.51), (4.13, 4.44), (5.06, 5.22)]:
        add_arrow(s, mid[3], y1, mid[3], y2, NAVY, Pt(1.25))
    add_arrow(s, xs[2] + cw - 0.30, 3.04, left[3], 3.04, GREEN, Pt(1.2))
    add_arrow(s, right[2], 4.75, left[3], 4.75, AMBER, Pt(1.2))

    add_text(s, 0.32, 6.78, 12.70, 0.38,
             "Decision logic: each checkpoint has its own scheduled scan window. The default tolerance is 15 minutes before / after the scheduled time; administrators can change the buffer in Settings.",
             11, MUTED, italic=True)


def build_incidents(prs, total):
    s = blank(prs)
    flow_header(
        s,
        "WORKFLOW  ·  02  /  INCIDENTS",
        "Incident Management, SLA & Reporting",
        "Exception handling workflow  |  Ticket creation, assignment, response, resolution and scheduled email reports",
        5,
        total,
    )
    xs, cw = lane_headers(
        s,
        ["SECURITY GUARD  |  MOBILE APP", "SMARTPATROL  |  TICKETING & SLA",
         "SO / FO / ASSIGNMENT MANAGER", "MANAGEMENT  |  WEB APP & EMAIL"],
        [BLUE, TEAL, AMBER, NAVY],
    )
    pad = 0.12
    bw = cw - 2 * pad

    diamond = add_diamond(s, xs[0] + 0.28, 1.76, cw - 0.56, 0.86, CREAM, BLUE, Pt(1.25))
    set_shape_text(diamond, [("Unexpected event identified", 10, INK, True),
                             ("during patrol?", 10, INK, True)], margin=0.16)
    add_text(s, xs[0] + cw / 2 + 0.10, 2.58, 0.40, 0.18, "YES", 9, GREEN, bold=True)

    guard = [
        (2.78, "Create incident ticket in\nSmartPatrol Mobile App"),
        (3.50, "Enter issue details and priority\n(High / Medium / Low)"),
        (4.22, "Attach supporting evidence:\nphotos / videos / voice recordings"),
        (4.94, "Submit ticket"),
    ]
    for y, text in guard:
        flow_box(s, xs[0] + pad, y, bw, 0.62, text, WHITE, BLUE, 10)
    add_arrow(s, xs[0] + cw / 2, 2.62, xs[0] + cw / 2, 2.78, BLUE, Pt(1.25))
    for y1, y2 in [(3.40, 3.50), (4.12, 4.22), (4.84, 4.94)]:
        add_arrow(s, xs[0] + cw / 2, y1, xs[0] + cw / 2, y2, BLUE, Pt(1.25))

    system = [
        (1.78, "Create ticket and record\ncreation timestamp"),
        (2.52, "Notify relevant supervisors\nand show ticket in open queue"),
        (3.26, "Start response / resolution\nclock and apply priority SLA"),
        (4.00, "Track response and resolution\ntimestamps against SLA targets"),
        (4.74, "Calculate SLA result"),
    ]
    for y, text in system:
        flow_box(s, xs[1] + pad, y, bw, 0.64, text, TEAL_SOFT, TEAL, 10)
    for y1, y2 in [(2.42, 2.52), (3.16, 3.26), (3.90, 4.00), (4.64, 4.74)]:
        add_arrow(s, xs[1] + cw / 2, y1, xs[1] + cw / 2, y2, TEAL, Pt(1.25))
    ortho_arrow(s, xs[0] + cw - pad, 5.25, xs[1] + pad, 2.10, TEAL, Pt(1.2), via_x=xs[1] - 0.05)

    manager = [
        (1.78, "Review new / open ticket\nand assess priority", WHITE, AMBER),
        (2.52, "Assign ticket to self or\nanother SO / FO / Manager", WHITE, AMBER),
        (3.26, "Acknowledge / respond;\nupdate progress and actions", WHITE, AMBER),
        (4.00, "Coordinate corrective action\nand verify issue resolution", WHITE, AMBER),
        (4.74, "Close ticket in mobile app", GREEN_SOFT, GREEN),
    ]
    for y, text, fill, line in manager:
        flow_box(s, xs[2] + pad, y, bw, 0.64, text, fill, line, 10)
    for y1, y2 in [(2.42, 2.52), (3.16, 3.26), (3.90, 4.00), (4.64, 4.74)]:
        add_arrow(s, xs[2] + cw / 2, y1, xs[2] + cw / 2, y2, AMBER, Pt(1.25))
    add_arrow(s, xs[1] + cw - pad, 2.10, xs[2] + pad, 2.10, AMBER, Pt(1.15))

    mgmt = [
        (1.78, 0.64, "Web App: monitor live ticket\nstatus and ownership", BLUE_SOFT, BLUE),
        (2.56, 0.70, "View ticket history, evidence,\nresponse and resolution times", BLUE_SOFT, BLUE),
        (3.40, 0.70, "SLA status by priority:\nMet / Breached (High / Medium / Low)", GREEN_SOFT, GREEN),
        (4.24, 0.78, "Auto-email reports:\nDaily / Weekly / Monthly\nat configured delivery time", BLUE_SOFT, BLUE),
        (5.16, 0.52, "Review performance & trends", WHITE, NAVY),
    ]
    for y, h, text, fill, line in mgmt:
        flow_box(s, xs[3] + pad, y, bw, h, text, fill, line, 10)
    add_arrow(s, xs[3] + cw / 2, 2.42, xs[3] + cw / 2, 2.56, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 3.26, xs[3] + cw / 2, 3.40, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 4.10, xs[3] + cw / 2, 4.24, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 5.02, xs[3] + cw / 2, 5.16, NAVY, Pt(1.25))
    ortho_arrow(s, xs[2] + cw - pad, 3.58, xs[3] + pad, 3.75, GREEN, Pt(1.2), via_x=xs[3] - 0.05)

    add_text(s, 0.32, 6.78, 12.70, 0.38,
             "Reporting fields: ticket creation time, first response time, resolution time, priority, assignee, closure status and SLA outcome. SLA thresholds are configurable by priority.",
             11, MUTED, italic=True)


def build_unscheduled(prs, total):
    s = blank(prs)
    flow_header(
        s,
        "WORKFLOW  ·  03  /  UNSCHEDULED PATROL",
        "QR Code Checkpoint Scan Patrolling",
        "Unscheduled / ad-hoc patrol workflow  |  Guards scan checkpoints during patrol without predefined scan times",
        6,
        total,
    )
    xs, cw = lane_headers(
        s,
        ["SECURITY GUARD  |  MOBILE APP", "SMARTPATROL  |  SYSTEM",
         "SO / FO / ASSIGNMENT MANAGER", "MANAGEMENT  |  WEB APP & EMAIL"],
        [BLUE, TEAL, AMBER, NAVY],
    )
    pad = 0.12
    bw = cw - 2 * pad

    guard = [
        (1.74, 0.58, "Start patrol\nOpen SmartPatrol Mobile App", BLUE_SOFT, BLUE, True),
        (2.42, 0.58, "Log in using individual\nGuard User ID and password", WHITE, BLUE, False),
        (3.10, 0.58, "Select Shift and Site\nfrom the dropdown menus", WHITE, BLUE, False),
        (3.78, 0.58, "Walk to any assigned checkpoint\nas per patrol instructions", WHITE, BLUE, False),
        (4.46, 0.58, "Scan the QR code displayed\nat the checkpoint", WHITE, BLUE, False),
        (5.14, 0.58, "Raise an incident ticket if\nan unexpected event is found", WHITE, BLUE, False),
    ]
    for y, h, text, fill, line, bold in guard:
        flow_box(s, xs[0] + pad, y, bw, h, text, fill, line, 10, bold)
    for y1, y2 in [(2.32, 2.42), (3.00, 3.10), (3.68, 3.78), (4.36, 4.46), (5.04, 5.14)]:
        add_arrow(s, xs[0] + cw / 2, y1, xs[0] + cw / 2, y2, BLUE, Pt(1.25))

    system = [
        (1.74, "Validate guard login and\nload permitted shift / site"),
        (2.50, "Validate QR code against\nregistered checkpoint and site"),
        (3.26, "Record scan timestamp,\nguard identity and checkpoint status"),
        (4.02, "Update real-time patrol dashboard\nand historical scan records"),
        (4.78, "For incidents: create ticket,\nrecord creation time and start SLA"),
    ]
    for y, text in system:
        flow_box(s, xs[1] + pad, y, bw, 0.66, text, TEAL_SOFT, TEAL, 10)
    for y1, y2 in [(2.40, 2.50), (3.16, 3.26), (3.92, 4.02), (4.68, 4.78)]:
        add_arrow(s, xs[1] + cw / 2, y1, xs[1] + cw / 2, y2, TEAL, Pt(1.25))
    ortho_arrow(s, xs[0] + cw - pad, 2.71, xs[1] + pad, 2.07, TEAL, Pt(1.2), via_x=xs[1] - 0.05)
    ortho_arrow(s, xs[0] + cw - pad, 4.75, xs[1] + pad, 2.83, TEAL, Pt(1.2), via_x=xs[1] - 0.05)
    ortho_arrow(s, xs[0] + cw - pad, 5.43, xs[1] + pad, 5.11, TEAL, Pt(1.2), via_x=xs[1] - 0.05)

    manager = [
        (1.74, "Review newly opened ticket\nand assess priority", WHITE, AMBER),
        (2.50, "Assign ticket to self or\nanother SO / FO / Manager", WHITE, AMBER),
        (3.26, "Acknowledge / respond;\nupdate actions and progress", WHITE, AMBER),
        (4.02, "Coordinate corrective action\nand verify issue resolution", WHITE, AMBER),
        (4.78, "Close ticket in SmartPatrol\nMobile App", GREEN_SOFT, GREEN),
    ]
    for y, text, fill, line in manager:
        flow_box(s, xs[2] + pad, y, bw, 0.66, text, fill, line, 10)
    for y1, y2 in [(2.40, 2.50), (3.16, 3.26), (3.92, 4.02), (4.68, 4.78)]:
        add_arrow(s, xs[2] + cw / 2, y1, xs[2] + cw / 2, y2, AMBER, Pt(1.25))
    ortho_arrow(s, xs[1] + cw - pad, 5.11, xs[2] + pad, 2.07, AMBER, Pt(1.2), via_x=xs[2] - 0.05)

    mgmt = [
        (1.74, 0.58, "Real-time Web App:\npatrol and ticket status", BLUE_SOFT, BLUE),
        (2.44, 0.58, "Historical reports:\ncheckpoint / guard / site-wise", BLUE_SOFT, BLUE),
        (3.14, 0.66, "Daily ticket metrics:\ncreation, response and resolution time", BLUE_SOFT, BLUE),
        (3.92, 0.66, "SLA outcome by priority:\nHigh / Medium / Low — Met / Breached", GREEN_SOFT, GREEN),
        (4.70, 0.70, "Auto-email Daily / Weekly / Monthly\nat configured delivery time", BLUE_SOFT, BLUE),
    ]
    for y, h, text, fill, line in mgmt:
        flow_box(s, xs[3] + pad, y, bw, h, text, fill, line, 10)
    add_arrow(s, xs[3] + cw / 2, 2.32, xs[3] + cw / 2, 2.44, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 3.02, xs[3] + cw / 2, 3.14, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 3.80, xs[3] + cw / 2, 3.92, NAVY, Pt(1.25))
    add_arrow(s, xs[3] + cw / 2, 4.58, xs[3] + cw / 2, 4.70, NAVY, Pt(1.25))
    ortho_arrow(s, xs[2] + cw - pad, 5.11, xs[3] + pad, 4.25, GREEN, Pt(1.2), via_x=xs[3] - 0.05)

    add_text(s, 0.32, 6.76, 12.70, 0.42,
             "Unscheduled patrol principle: there is no predefined checkpoint scan time, no ±15-minute scan window and no automatic MISSED status based on time. Patrol scans are recorded whenever the guard reaches a checkpoint. Ticket SLA timing remains applicable to incidents.",
             11, MUTED, italic=True)


def build_thanks(prs, total):
    s = blank(prs)
    add_rect(s, 0, 0, 13.333, 7.5, NAVY)
    add_rect(s, 0, 0, 0.16, 7.5, TEAL)
    add_rect(s, 0, 7.18, 13.333, 0.32, NAVY_DEEP)
    add_logo(s, 0.50, 0.32, 1.10)

    add_text(s, 1.78, 0.42, 8.0, 0.28, "CLOUDGEN TECHNOLOGIES", 13, GOLD, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 1.78, 0.72, 8.0, 0.26, TAGLINE, 13, CYAN, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 10.1, 0.48, 2.85, 0.28, "THANK YOU", 12, CYAN, bold=True, align=PP_ALIGN.RIGHT)

    add_text(s, 0.50, 1.70, 12.3, 0.70, "Thank You", 42, WHITE, bold=True)
    add_text(s, 0.52, 2.42, 12.2, 0.40,
             "We welcome the opportunity to digitize your guard tours with SmartPatrol QR checkpoint scan patrolling.",
             16, RGBColor(0xD5, 0xE2, 0xE8))

    add_round(s, 0.50, 3.05, 12.32, 2.55, NAVY_MID, None, adj=0.05)
    add_text(s, 0.74, 3.20, 11.9, 0.32, COMPANY, 20, WHITE, bold=True)
    add_text(s, 0.74, 3.56, 11.9, 0.30, ADDRESS, 14, RGBColor(0xD5, 0xE2, 0xE8))
    add_text(s, 0.74, 3.96, 11.9, 0.28, f"Mobile:  {MOBILE}", 15, CYAN, bold=True)
    add_text(s, 0.74, 4.30, 11.9, 0.28, f"Email:  {EMAILS}", 15, CYAN, bold=True)
    add_text(s, 0.74, 4.64, 11.9, 0.28, f"Website:  {WEBSITE}", 15, CYAN, bold=True)
    add_text(s, 0.74, 5.08, 11.9, 0.32, PILLARS, 13, GOLD)

    add_text(s, 0.50, 5.82, 12.3, 0.30, TAGLINE, 14, WHITE, bold=True)
    add_text(s, 0.50, 6.16, 12.3, 0.28,
             "QR checkpoint scans  ·  Face attendance  ·  Visitor and vehicle control  ·  Incident tickets  ·  CCTV AI alerts",
             13, RGBColor(0xC5, 0xD4, 0xDC))

    add_text(s, 0.50, 7.20, 10.4, 0.26, f"{WEBSITE}   ·   {MOBILE}   ·   sales@cloudgentechnologies.com",
             10, CYAN, anchor=MSO_ANCHOR.MIDDLE)
    add_text(s, 11.3, 7.20, 1.7, 0.26, f"{total}  /  {total}", 10, CYAN, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)


def set_core_props(prs):
    prs.core_properties.title = "SmartPatrol QR Code Checkpoint Scan Patrolling"
    prs.core_properties.author = COMPANY
    prs.core_properties.subject = "QR checkpoint scan patrolling: problem, benefits and operating workflows"
    prs.core_properties.category = "SmartPatrol"
    prs.core_properties.keywords = "SmartPatrol, QR checkpoint, guard tour, CloudGen Technologies"
    prs.core_properties.comments = (
        "CloudGen Technologies SmartPatrol QR checkpoint scan patrolling overview."
    )


def main():
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    total = 7
    build_intro(prs, total)
    build_problem(prs, total)
    build_benefits(prs, total)
    build_scheduled(prs, total)
    build_incidents(prs, total)
    build_unscheduled(prs, total)
    build_thanks(prs, total)
    set_core_props(prs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(OUT))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
