"""PDF / LaTeX export for generated question papers.

The paper arrives from the client (faculty can edit it before exporting), so its shape is not
trusted and every value, numbers included, is escaped for the target format."""
import re
from io import BytesIO
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


# Symbols pdflatex has no text glyph for; without these the exported file does not compile.
_LATEX_MATH = {
    "≤": r"\leq", "≥": r"\geq", "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv", "±": r"\pm",
    "×": r"\times", "÷": r"\div", "·": r"\cdot", "−": "-", "→": r"\rightarrow", "←": r"\leftarrow",
    "↔": r"\leftrightarrow", "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow", "∞": r"\infty", "√": r"\surd",
    "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∂": r"\partial", "∇": r"\nabla", "∈": r"\in", "∉": r"\notin",
    "⊂": r"\subset", "⊆": r"\subseteq", "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset", "∀": r"\forall",
    "∃": r"\exists", "∧": r"\wedge", "∨": r"\vee", "¬": r"\neg", "⊕": r"\oplus", "°": r"^{\circ}",
    "²": "^{2}", "³": "^{3}", "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "ε": r"\epsilon",
    "θ": r"\theta", "λ": r"\lambda", "μ": r"\mu", "µ": r"\mu", "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma",
    "τ": r"\tau", "φ": r"\phi", "ω": r"\omega", "Δ": r"\Delta", "Σ": r"\Sigma", "Ω": r"\Omega",
}
_LATEX_ESCAPES.update({char: rf"\ensuremath{{{command}}}" for char, command in _LATEX_MATH.items()})

# Control characters and lone surrogates: invalid in both formats, and the latter can't be encoded.
_UNPRINTABLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
_OPTION_LABEL = re.compile(r"^\(?([A-Za-z])[).:]\s*(?=\S)")


def _clean(value) -> str:
    """Printable text with single line breaks."""
    text = _UNPRINTABLE.sub("", "" if value is None else str(value))
    return re.sub(r"\s*\n\s*", "\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _escape(text) -> str:
    escaped = "".join(_LATEX_ESCAPES.get(char, char) for char in _clean(text))
    return escaped.replace("\n", r"\newline ")


def _title(text) -> str:
    """Escaped text for a heading: always one line."""
    return _escape(" ".join(_clean(text).split()))


def _markup(text) -> str:
    """Text for a reportlab Paragraph, which parses its input as XML."""
    return xml_escape(_clean(text)).replace("\n", "<br/>")


def paper_sections(paper: dict) -> list[dict]:
    sections = paper.get("sections")
    return [s for s in sections if isinstance(s, dict)] if isinstance(sections, list) else []


def _questions(section: dict) -> list[dict]:
    questions = section.get("questions")
    return [q for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []


def _options(question: dict) -> list[str]:
    """Option texts. The export adds A), B), ... itself, so labels the model wrote are dropped when
    every option carries its own letter."""
    options = question.get("options")
    options = [_clean(o) for o in options][:26] if isinstance(options, list) else []
    labels = [_OPTION_LABEL.match(o) for o in options]
    if options and all(m and m.group(1).upper() == chr(65 + i) for i, m in enumerate(labels)):
        return [o[m.end():] for o, m in zip(options, labels)]
    return options


def paper_to_latex(paper: dict) -> str:
    title = _title(paper.get("course_code") or "Question Paper")
    total = _title(paper.get("total_marks") or 0)
    duration = _title(paper.get("duration_mins") or 0)
    lines = [
        r"\documentclass[12pt]{article}",
        r"\usepackage[margin=1in]{geometry}",
        r"\usepackage[T1]{fontenc}",  # without it < > | print as other characters
        r"\usepackage{enumitem}",
        r"\setlength{\parindent}{0pt}",
        rf"\title{{{title} --- Question Paper}}",
        r"\date{}",
        r"\begin{document}",
        r"\maketitle",
        rf"\textbf{{Maximum Marks: {total}}} \hfill \textbf{{Duration: {duration} minutes}}",
        r"\vspace{1em}",
    ]

    question_number = 0
    for section in paper_sections(paper):
        lines.append(rf"\section*{{{_title(section.get('name') or 'Section')}}}")
        if not _questions(section):
            continue  # an empty enumerate does not compile
        lines.append(r"\begin{enumerate}[leftmargin=*]")
        for question in _questions(section):
            question_number += 1
            lines.append(
                rf"\item {{}}{_escape(question.get('question', ''))} \hfill [{_title(question.get('marks', 0))} marks]"
            )
            options = _options(question)
            if options:
                lines.append(r"\begin{enumerate}[label=\Alph*), leftmargin=2em]")
                for option in options:
                    lines.append(rf"\item {{}}{_escape(option)}")
                lines.append(r"\end{enumerate}")
        lines.append(r"\end{enumerate}")

    lines.extend([r"\newpage", r"\section*{Answer Key}"])
    for section in paper_sections(paper):
        lines.append(rf"\subsection*{{{_title(section.get('name') or 'Section')}}}")
        if not _questions(section):
            continue  # an empty enumerate does not compile
        lines.append(r"\begin{enumerate}[leftmargin=*]")
        for question in _questions(section):
            lines.append(rf"\item {{}}{_escape(question.get('answer', ''))}")
        lines.append(r"\end{enumerate}")

    lines.append(r"\end{document}")
    return "\n".join(lines) + "\n"


def paper_to_pdf(paper: dict) -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.9 * inch,
        rightMargin=0.9 * inch,
        topMargin=0.8 * inch,
        bottomMargin=0.8 * inch,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("PaperTitle", parent=styles["Title"], fontSize=18, leading=22)
    meta_style = ParagraphStyle("Meta", parent=styles["Normal"], fontSize=11, spaceAfter=14)
    section_style = ParagraphStyle("Section", parent=styles["Heading2"], fontSize=13, spaceBefore=12)
    question_style = ParagraphStyle("Question", parent=styles["Normal"], fontSize=11, leading=15, spaceAfter=4)
    option_style = ParagraphStyle("Option", parent=question_style, leftIndent=18, spaceAfter=2)
    answer_style = ParagraphStyle("Answer", parent=question_style, leftIndent=14, textColor="#333333")

    story = [
        Paragraph(_markup(paper.get("course_code") or "Question Paper"), title_style),
        Paragraph(
            f"Maximum Marks: {_markup(paper.get('total_marks') or 0)} &nbsp;&nbsp; Duration: {_markup(paper.get('duration_mins') or 0)} minutes",
            meta_style,
        ),
    ]
    for section in paper_sections(paper):
        story.append(Paragraph(_markup(section.get("name") or "Section"), section_style))
        for index, question in enumerate(_questions(section), 1):
            story.append(
                Paragraph(
                    f"<b>Q{index}.</b> {_markup(question.get('question', ''))} "
                    f"<i>[{_markup(question.get('marks', 0))} marks]</i>",
                    question_style,
                )
            )
            for option_index, option in enumerate(_options(question)):
                option_letter = chr(65 + option_index)
                story.append(Paragraph(f"{option_letter}) {_markup(option)}", option_style))
            story.append(Spacer(1, 6))

    story.append(PageBreak())
    story.append(Paragraph("Answer Key", title_style))
    for section in paper_sections(paper):
        story.append(Paragraph(_markup(section.get("name") or "Section"), section_style))
        for index, question in enumerate(_questions(section), 1):
            story.append(
                Paragraph(
                    f"Q{index}. {_markup(question.get('answer', ''))}",
                    answer_style,
                )
            )
            story.append(Spacer(1, 4))

    doc.build(story)
    return buffer.getvalue()
