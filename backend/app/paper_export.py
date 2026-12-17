"""PDF / LaTeX export for generated question papers."""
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


def _escape(text) -> str:
    return "".join(_LATEX_ESCAPES.get(char, char) for char in str(text))


def _sections(paper: dict) -> list[dict]:
    return paper.get("sections") or []


def paper_to_latex(paper: dict) -> str:
    title = _escape(paper.get("course_code") or "Question Paper")
    total = paper.get("total_marks") or 0
    duration = paper.get("duration_mins") or 0
    lines = [
        r"\documentclass[12pt]{article}",
        r"\usepackage[margin=1in]{geometry}",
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
    for section in _sections(paper):
        lines.append(rf"\section*{{{_escape(section.get('name') or 'Section')}}}")
        lines.append(r"\begin{enumerate}[leftmargin=*]")
        for question in section.get("questions") or []:
            question_number += 1
            lines.append(
                rf"\item {_escape(question.get('question', ''))} \hfill [{question.get('marks', 0)} marks]"
            )
            options = question.get("options") or []
            if options:
                lines.append(r"\begin{enumerate}[label=\Alph*), leftmargin=2em]")
                for option in options:
                    lines.append(rf"\item {_escape(option)}")
                lines.append(r"\end{enumerate}")
        lines.append(r"\end{enumerate}")

    lines.extend([r"\newpage", r"\section*{Answer Key}"])
    for section in _sections(paper):
        lines.append(rf"\subsection*{{{_escape(section.get('name') or 'Section')}}}")
        lines.append(r"\begin{enumerate}[leftmargin=*]")
        for question in section.get("questions") or []:
            lines.append(rf"\item {_escape(question.get('answer', ''))}")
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
        Paragraph(xml_escape(paper.get("course_code") or "Question Paper"), title_style),
        Paragraph(
            f"Maximum Marks: {paper.get('total_marks') or 0} &nbsp;&nbsp; Duration: {paper.get('duration_mins') or 0} minutes",
            meta_style,
        ),
    ]
    for section in _sections(paper):
        story.append(Paragraph(xml_escape(section.get("name") or "Section"), section_style))
        for index, question in enumerate(section.get("questions") or [], 1):
            story.append(
                Paragraph(
                    f"<b>Q{index}.</b> {xml_escape(question.get('question', ''))} "
                    f"<i>[{question.get('marks', 0)} marks]</i>",
                    question_style,
                )
            )
            for option_index, option in enumerate(question.get("options") or []):
                option_letter = chr(65 + option_index)
                story.append(Paragraph(f"{option_letter}) {xml_escape(option)}", option_style))
            story.append(Spacer(1, 6))

    story.append(PageBreak())
    story.append(Paragraph("Answer Key", title_style))
    for section in _sections(paper):
        story.append(Paragraph(xml_escape(section.get("name") or "Section"), section_style))
        for index, question in enumerate(section.get("questions") or [], 1):
            story.append(
                Paragraph(
                    f"Q{index}. {xml_escape(question.get('answer', ''))}",
                    answer_style,
                )
            )
            story.append(Spacer(1, 4))

    doc.build(story)
    return buffer.getvalue()
