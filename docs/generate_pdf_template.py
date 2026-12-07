"""
Quilr AI — Reusable PDF Document Generator Template
====================================================
Usage:
  1. Copy this file and rename for your document
  2. Update DOCUMENT_TITLE, DOCUMENT_SUBTITLE, and VERSION
  3. Replace the build_content() function with your sections
  4. Add your screenshots to the same directory
  5. Run: python your_document.py
"""

import os
import importlib
import subprocess
import sys


def _ensure(module, package=None):
    """Import a module, pip-installing its package first if it's missing."""
    try:
        return importlib.import_module(module)
    except ImportError:
        package = package or module
        print(f"Installing missing dependency: {package} ...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", package])
        return importlib.import_module(module)


# Auto-install dependencies if they aren't already present.
FPDF = _ensure("fpdf", "fpdf2").FPDF
Image = _ensure("PIL.Image", "Pillow")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE_DIR, "QuilrIcons", "logo_128x128.png")

# ─── CONFIGURE THESE FOR YOUR DOCUMENT ───
DOCUMENT_TITLE = "Your Document Title"
DOCUMENT_SUBTITLE = "Subtitle or Description"
VERSION = "2025.10.31"
OUTPUT_FILENAME = "Quilr-AI-Your-Document.pdf"
# ──────────────────────────────────────────

OUTPUT_PDF = os.path.join(BASE_DIR, OUTPUT_FILENAME)

# Brand colors
C_PURPLE = (110, 60, 190)
C_DARK = (30, 30, 42)
C_ACCENT = (0, 200, 200)
C_WHITE = (255, 255, 255)
C_TEXT = (40, 40, 50)
C_GRAY = (100, 100, 115)
C_TBL_HD = (75, 45, 150)
C_TBL_ALT = (248, 246, 255)
C_BORDER = (200, 195, 215)

PAGE_W = 210
MARGIN = 18
CONTENT_W = PAGE_W - 2 * MARGIN  # 174
PAGE_BOTTOM = 280


class QuilrPDF(FPDF):
    """Quilr AI branded PDF generator with helper methods."""

    def __init__(self):
        super().__init__()
        self.set_auto_page_break(auto=False)
        self.set_margins(MARGIN, MARGIN, MARGIN)

    def _check_space(self, needed):
        """Add a new page if not enough space remains."""
        if self.get_y() + needed > PAGE_BOTTOM:
            self.add_page()

    def header(self):
        if self.page_no() > 1:
            self.set_fill_color(*C_DARK)
            self.rect(0, 0, PAGE_W, 10, "F")
            self.set_font("Helvetica", "B", 7)
            self.set_text_color(*C_WHITE)
            self.set_xy(MARGIN, 2.5)
            self.cell(0, 5, f"Quilr AI - {DOCUMENT_TITLE}")
            self.set_xy(0, 2.5)
            self.cell(PAGE_W - MARGIN, 5, f"Page {self.page_no()}", align="R")
            self.set_y(16)

    def footer(self):
        self.set_y(-10)
        self.set_font("Helvetica", "I", 7)
        self.set_text_color(*C_GRAY)
        self.cell(0, 5, "Quilr AI | Adapt AI Securely", align="C")

    # ─── TEXT HELPERS ───

    def section_title(self, title):
        """Large purple section heading with accent underline."""
        self._check_space(20)
        self.ln(4)
        self.set_font("Helvetica", "B", 14)
        self.set_text_color(*C_PURPLE)
        self.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        y = self.get_y()
        self.set_draw_color(*C_ACCENT)
        self.set_line_width(0.7)
        self.line(MARGIN, y, 100, y)
        self.set_line_width(0.2)
        self.ln(4)

    def sub_title(self, title):
        """Smaller dark sub-heading."""
        self._check_space(14)
        self.ln(2)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*C_DARK)
        self.cell(0, 7, title, new_x="LMARGIN", new_y="NEXT")
        self.ln(2)

    def body(self, text):
        """Standard body paragraph."""
        self._check_space(8)
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(*C_TEXT)
        self.multi_cell(0, 5.5, text)
        self.ln(1)

    def bullet(self, text, indent=22):
        """Bulleted list item."""
        self._check_space(8)
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(*C_TEXT)
        self.set_x(indent)
        self.cell(5, 5.5, "-")
        self.set_x(indent + 5)
        self.multi_cell(CONTENT_W - indent, 5.5, text)
        self.ln(0.5)

    def numbered(self, num, text, indent=22):
        """Numbered list item with purple number."""
        self._check_space(8)
        self.set_font("Helvetica", "B", 9.5)
        self.set_text_color(*C_PURPLE)
        self.set_x(indent)
        self.cell(7, 5.5, f"{num}.")
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(*C_TEXT)
        self.set_x(indent + 7)
        self.multi_cell(CONTENT_W - indent - 7, 5.5, text)
        self.ln(0.5)

    # ─── COMPONENT HELPERS ───

    def info_box(self, text):
        """Blue info callout box with icon."""
        self._check_space(18)
        self.ln(2)
        self.set_font("Helvetica", "", 9)
        lines = self.multi_cell(CONTENT_W - 16, 5, text, dry_run=True, output="LINES")
        h = max(14, len(lines) * 5 + 6)
        self._check_space(h + 4)
        y = self.get_y()
        self.set_fill_color(230, 245, 255)
        self.set_draw_color(0, 150, 220)
        self.rect(MARGIN, y, CONTENT_W, h, "DF")
        self.set_fill_color(0, 150, 220)
        self.ellipse(MARGIN + 3, y + 2, 6, 6, "F")
        self.set_font("Helvetica", "B", 7)
        self.set_text_color(*C_WHITE)
        self.set_xy(MARGIN + 3.5, y + 2)
        self.cell(5, 6, "i", align="C")
        self.set_xy(MARGIN + 12, y + 3)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*C_TEXT)
        self.multi_cell(CONTENT_W - 16, 5, text)
        self.set_y(y + h + 3)

    def table(self, headers, rows, col_widths=None):
        """Styled table with purple header and alternating row colors."""
        if col_widths is None:
            col_widths = [CONTENT_W / len(headers)] * len(headers)
        self._check_space(20)
        self.ln(2)
        # Header
        self.set_font("Helvetica", "B", 8.5)
        self.set_fill_color(*C_TBL_HD)
        self.set_text_color(*C_WHITE)
        self.set_draw_color(*C_BORDER)
        for i, h in enumerate(headers):
            self.cell(col_widths[i], 8, f"  {h}", border=1, fill=True)
        self.ln()
        # Rows
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*C_TEXT)
        for r_idx, row in enumerate(rows):
            cell_lines = []
            max_h = 6
            for i, cell in enumerate(row):
                lines = self.multi_cell(col_widths[i] - 2, 5, str(cell), dry_run=True, output="LINES")
                cell_lines.append(lines)
                max_h = max(max_h, len(lines) * 5)
            self._check_space(max_h + 1)
            bg = C_TBL_ALT if r_idx % 2 == 0 else C_WHITE
            self.set_fill_color(*bg)
            y_start = self.get_y()
            x_start = self.get_x()
            for i, cell in enumerate(row):
                x = x_start + sum(col_widths[:i])
                self.set_xy(x, y_start)
                self.rect(x, y_start, col_widths[i], max_h, "DF")
                self.set_xy(x + 1, y_start)
                for line in cell_lines[i]:
                    self.set_x(x + 1)
                    self.cell(col_widths[i] - 2, 5, line)
                    self.ln(5)
            self.set_y(y_start + max_h)
        self.ln(3)

    def code_block(self, text):
        """Dark-themed code block with page overflow handling."""
        self.ln(2)
        self.set_font("Courier", "", 7)
        lines = text.split("\n")
        line_h = 4
        chunk_lines = []
        current_chunk = []
        for line in lines:
            current_chunk.append(line)
            if len(current_chunk) * line_h + 6 > (PAGE_BOTTOM - 20):
                chunk_lines.append(current_chunk[:-1])
                current_chunk = [line]
        if current_chunk:
            chunk_lines.append(current_chunk)
        for chunk in chunk_lines:
            block_h = len(chunk) * line_h + 6
            self._check_space(block_h)
            y = self.get_y()
            self.set_fill_color(38, 38, 50)
            self.set_draw_color(80, 70, 120)
            self.set_text_color(210, 210, 220)
            self.rect(MARGIN, y, CONTENT_W, block_h, "DF")
            self.set_xy(MARGIN + 2, y + 3)
            for line in chunk:
                self.set_x(MARGIN + 2)
                self.cell(CONTENT_W - 4, line_h, line[:120])
                self.ln(line_h)
            self.set_y(y + block_h + 2)
        self.set_text_color(*C_TEXT)

    def screenshot(self, img_path, caption=""):
        """Insert a screenshot image with optional caption. Height capped at 90mm."""
        if not os.path.exists(img_path):
            return
        self.ln(3)
        img = Image.open(img_path)
        aspect = img.height / img.width
        w = min(165, CONTENT_W)
        h = w * aspect
        if h > 90:
            h = 90
            w = h / aspect
        self._check_space(h + (8 if caption else 2))
        x = (PAGE_W - w) / 2
        self.set_draw_color(*C_BORDER)
        self.set_line_width(0.3)
        y = self.get_y()
        self.rect(x - 0.5, y - 0.5, w + 1, h + 1, "D")
        self.image(img_path, x=x, y=y, w=w, h=h)
        self.set_y(y + h + 1)
        if caption:
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(*C_GRAY)
            self.cell(0, 6, caption, align="C", new_x="LMARGIN", new_y="NEXT")
        self.ln(2)


def build_cover(pdf):
    """Generates the branded cover page."""
    pdf.add_page()
    pdf.set_fill_color(*C_DARK)
    pdf.rect(0, 0, PAGE_W, 297, "F")
    if os.path.exists(LOGO_PATH):
        pdf.image(LOGO_PATH, x=80, y=45, w=50)
    pdf.set_y(110)
    pdf.set_font("Helvetica", "B", 28)
    pdf.set_text_color(*C_WHITE)
    pdf.cell(0, 14, DOCUMENT_TITLE, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 16)
    pdf.set_text_color(*C_ACCENT)
    pdf.cell(0, 10, DOCUMENT_SUBTITLE, align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)
    pdf.set_draw_color(*C_ACCENT)
    pdf.set_line_width(0.8)
    pdf.line(60, pdf.get_y(), 150, pdf.get_y())
    pdf.ln(10)
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(180, 180, 195)
    pdf.cell(0, 8, "Quilr AI | Adapt AI Securely", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, f"Version {VERSION}", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_fill_color(*C_ACCENT)
    pdf.rect(0, 287, PAGE_W, 10, "F")


def build_toc(pdf, items):
    """Generates a table of contents page from a list of strings."""
    pdf.add_page()
    pdf.section_title("Table of Contents")
    pdf.ln(4)
    for item in items:
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(*C_TEXT)
        pdf.cell(0, 8, item, new_x="LMARGIN", new_y="NEXT")


def build_content(pdf):
    """
    ═══════════════════════════════════════════════════
    REPLACE THIS FUNCTION WITH YOUR DOCUMENT CONTENT
    ═══════════════════════════════════════════════════

    Available methods on `pdf`:

    TEXT:
      pdf.section_title("Title")       - Large purple heading with accent line
      pdf.sub_title("Subtitle")        - Smaller dark sub-heading
      pdf.body("Paragraph text")       - Standard body paragraph
      pdf.bullet("Item text")          - Bulleted list item
      pdf.numbered(1, "Step text")     - Numbered step with purple number
      pdf.ln(N)                        - Add N mm of vertical spacing

    COMPONENTS:
      pdf.info_box("Note text")        - Blue info callout box
      pdf.table(headers, rows, widths) - Styled table (widths optional)
      pdf.code_block("code text")      - Dark code block
      pdf.screenshot(path, caption)    - Screenshot image with caption

    TIPS:
      - No need to call add_page() — space is managed automatically
      - Tables: col_widths should sum to 174 (page width minus margins)
      - Screenshots: height is capped at 90mm, auto-centered
      - Code blocks: auto-split across pages if too long
    """

    # ── Example Section ──
    pdf.section_title("1. Overview")
    pdf.body("Replace this with your document content.")

    pdf.section_title("2. Prerequisites")
    pdf.table(
        ["Requirement", "Details"],
        [
            ["Quilr AI tenant access", "Admin role with required permissions"],
            ["[Requirement]", "[Details]"],
        ],
        col_widths=[55, 119],
    )

    pdf.section_title("3. Part 1 - [Your Section]")
    pdf.sub_title("Step 1: [Your Step]")
    pdf.numbered(1, "Log in to the Quilr AI console.")
    pdf.numbered(2, "[Your instruction here].")
    pdf.info_box("Replace this with a helpful note or recommendation.")

    # pdf.screenshot("your-screenshot.png", "Figure 1: Description")

    pdf.section_title("4. Troubleshooting")
    pdf.table(
        ["Issue", "Resolution"],
        [
            ["[Issue description]", "[How to resolve]"],
            ["[Issue description]", "[How to resolve]"],
        ],
        col_widths=[55, 119],
    )

    pdf.section_title("5. Summary")
    pdf.table(
        ["Step", "Action", "Location"],
        [
            ["1", "[Action]", "[Navigation path]"],
            ["2", "[Action]", "[Navigation path]"],
        ],
        col_widths=[15, 65, 94],
    )


def main():
    pdf = QuilrPDF()

    # Cover page
    build_cover(pdf)

    # Table of Contents
    build_toc(pdf, [
        "1.  Overview",
        "2.  Prerequisites",
        "3.  Part 1 - [Your Section]",
        "4.  Troubleshooting",
        "5.  Summary",
    ])

    # Document content
    build_content(pdf)

    pdf.output(OUTPUT_PDF)
    print(f"PDF generated: {OUTPUT_PDF}")


if __name__ == "__main__":
    main()
