"""Render a structured ConcallSummary into clean human-readable Markdown."""

from src.models import ConcallSummary


def render_markdown(summary: ConcallSummary) -> str:
    """Format a ConcallSummary as a clean Markdown report."""
    lines = [
        f"# {summary.company} ({summary.nse_symbol}) — {summary.quarter} Earnings Call",
        "",
        f"- **Call / Filing Date:** {summary.call_date}",
        f"- **BSE Scrip Code:** {summary.scrip_code}",
        f"- **Source:** {summary.source} ([Filing PDF]({summary.source_url}))",
    ]
    if summary.sector:
        lines.append(f"- **Sector:** {summary.sector}")
    if summary.management_tone:
        lines.append(f"- **Management Tone:** {summary.management_tone}")
    lines.append("")

    lines.append("## TL;DR")
    if summary.tldr:
        lines.extend(f"- {item}" for item in summary.tldr)
    else:
        lines.append("_No TL;DR points extracted._")
    lines.append("")

    lines.append("## Management Commentary")
    if summary.management_commentary:
        lines.extend(f"- {item}" for item in summary.management_commentary)
    else:
        lines.append("_None noted._")
    lines.append("")

    lines.append("## Guidance & Outlook")
    if summary.guidance:
        lines.extend(f"- {item}" for item in summary.guidance)
    else:
        lines.append("_No explicit forward guidance stated._")
    lines.append("")

    lines.append("## Segment / Vertical Performance")
    if summary.segment_performance:
        lines.append("| Segment | Notes |")
        lines.append("| --- | --- |")
        for seg in summary.segment_performance:
            notes = seg.notes.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| **{seg.segment}** | {notes} |")
    else:
        lines.append("_No segment breakdown provided._")
    lines.append("")

    lines.append("## Key Numbers Called Out")
    if summary.key_metrics:
        lines.append("| Metric | Value | Context |")
        lines.append("| --- | --- | --- |")
        for m in summary.key_metrics:
            val = m.value.replace("|", "\\|")
            ctx = m.context.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| **{m.metric}** | {val} | {ctx} |")
    else:
        lines.append("_No quantitative metrics extracted._")
    lines.append("")

    lines.append("## Notable Analyst Q&A")
    if summary.notable_qa:
        for i, qa in enumerate(summary.notable_qa, 1):
            lines.append(f"### {i}. {qa.asked_by}")
            lines.append(f"**Q:** {qa.question}")
            lines.append(f"**A:** {qa.answer}")
            lines.append("")
    else:
        lines.append("_No Q&A recorded._")
        lines.append("")

    lines.append("## Risks & Concerns")
    if summary.risks:
        lines.extend(f"- {r}" for r in summary.risks)
    else:
        lines.append("_No explicit risks flagged._")
    lines.append("")

    return "\n".join(lines)
