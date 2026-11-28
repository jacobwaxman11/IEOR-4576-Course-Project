"""The final deck's contract: every number is a token with a named source.

The deck generator is only trustworthy if a slide cannot show a number that no
repository file produces. These tests pin the token parser and formatter, the
registry's provenance, the title-slide placeholders, the planned-slide gate and
the layout rule, and they build a small deck from a fixture so they run without
the benchmark's ``results/`` or ``eval/`` artefacts.
"""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DECK = ROOT / "report" / "final_deck.md"

_spec = importlib.util.spec_from_file_location(
    "build_final_deck", ROOT / "report" / "build_final_deck.py")
deck = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = deck
_spec.loader.exec_module(deck)

TITLE = """## Title

- A test deck
- A subtitle
- [Name 1] ([UNI 1])
- [Name 2] ([UNI 2])
- [Name 3] ([UNI 3])
- [Name 4] ([UNI 4])

  Notes for the title slide.
"""

NUMBERS = """## Numbers

> The formation window is {{cfg.formation_months}} months and the paper's top-20 mean is {{paper.t1.top20.w1.employed.mean}}.

- A bullet with a formatted token {{cfg.trading_months|num0}} and the same paper mean {{paper.t1.top20.w1.employed.mean|pct2}}
- A bullet with **bold** text

  Source: configs/config.yaml and scripts/paper_cells.json.
"""

MISSING = """## Extension

> A planned number.

- Top 20 earns {{ext.e1.top20.p2003_2026.mean}} a month
- The break-even spread is {{ext.costs.breakeven_spread_bp}} basis points

  Source: results/extension/e1_frozen/tables/monthly_returns.parquet.
"""


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "deck.md"
    path.write_text(body, encoding="utf-8")
    return path


def test_token_parser_accepts_key_and_format():
    matches = deck.TOKEN.findall("a {{rep.t1.top20.w1.employed.mean|pct2}} b {{cfg.formation_months}}")
    assert matches == [("rep.t1.top20.w1.employed.mean", "pct2"), ("cfg.formation_months", "")]


def test_format_value_is_explicit_about_units():
    assert deck.format_value(12.345, "pct2") == "12.35%"
    assert deck.format_value(12.345, "num1") == "12.3"
    assert deck.format_value(1881.0, "count1") == "1,881"
    assert deck.format_value(4.9, "count1") == "4.9"
    with pytest.raises(deck.TokenError):
        deck.format_value(1.0, "percent")


def test_split_table_row_keeps_token_pipes():
    cells = deck.split_table_row("| {{rep.t1.top5.w0.employed.mean|pct2}} | paper |")
    assert cells == ["{{rep.t1.top5.w0.employed.mean|pct2}}", "paper"]


def test_parse_source_captures_planned_block():
    slides = deck.parse_source(
        "## E1\n\n> Takeaway.\n\n- Bullet.\n\n<!-- planned: needs results -->\n\n  Note.\n")
    assert len(slides) == 1
    assert slides[0].planned == "needs results"
    assert slides[0].bullets == ["Bullet."]
    assert slides[0].notes == ["Note."]


def test_unknown_token_fails_the_build():
    with pytest.raises(deck.TokenError):
        deck.resolve_token("not.a.token", None, draft=False)
    missing = deck.resolve_token("not.a.token", None, draft=True)
    assert missing["missing"] is True


def test_every_registry_entry_names_an_existing_producing_script():
    assert deck.REGISTRY, "the registry is empty"
    for key, source in deck.REGISTRY.items():
        path = ROOT / source.script
        assert path.is_file(), f"{key} names a missing producing script {source.script}"


def _slide_text(slides) -> str:
    parts: list[str] = []
    for slide in slides:
        parts += [slide.title, slide.takeaway, *slide.bullets, *slide.notes]
        parts += [cell for row in slide.table for cell in row]
        parts += [caption for caption, _ in slide.images]
        for card in slide.cards:
            parts += [card.title, *card.bullets]
    return "\n".join(parts)


def test_every_token_in_the_deck_source_is_registered():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    used = {match[0] for match in deck.TOKEN.findall(_slide_text(slides))}
    assert used, "the deck source has no tokens"
    assert used <= set(deck.REGISTRY), f"unregistered tokens: {sorted(used - set(deck.REGISTRY))}"


def test_title_slide_has_four_placeholders_and_no_name():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    title = next(slide for slide in slides if slide.title.lower() == "title")
    placeholders = [line for line in title.bullets
                    if deck.re.fullmatch(r"\[Name \d\] \(\[UNI \d\]\)", line)]
    assert len(placeholders) == 4
    assert not any(deck.base.HAO in line for line in title.bullets)
    assert all("Hao" not in line and "Wang" not in line for line in title.bullets)


def test_every_source_slide_has_speaker_notes():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    for slide in slides:
        assert slide.notes, f"slide {slide.title!r} has no speaker notes"


def test_main_deck_is_short_and_draft_renders_the_skeletons():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    main = [slide for slide in slides if not slide.planned]
    planned = [slide for slide in slides if slide.planned]
    assert len(main) < 13
    assert planned, "the extension skeletons must be planned slides"
    assert len(slides) == 13


def test_build_writes_a_sourced_deck_and_an_audit_csv(tmp_path):
    source = _write(tmp_path, TITLE + NUMBERS)
    out = tmp_path / "deck.pptx"
    audit = tmp_path / "sources.csv"
    summary = deck.build(source, out, audit, draft=False)
    assert summary["slides"] == 2
    assert summary["missing"] == 0
    assert summary["text_blocks_checked"] > 0

    rows = list(csv.DictReader(audit.open(encoding="utf-8")))
    assert rows, "no token rows were audited"
    for row in rows:
        assert row["token"] and row["value"]
        assert row["file"] and (ROOT / row["file"]).is_file()
        assert row["selector"]
        assert not Path(row["file"]).is_absolute()
        assert (ROOT / row["producing_script"]).is_file()
    assert {row["token"] for row in rows} >= {
        "cfg.formation_months", "paper.t1.top20.w1.employed.mean"}

    from pptx import Presentation
    text = "\n".join(shape.text_frame.text for slide in Presentation(out).slides
                     for shape in slide.shapes if shape.has_text_frame)
    assert "12 months" in text
    assert "0.90%" in text
    assert "{{" not in text


def test_draft_marks_missing_tokens_in_red(tmp_path):
    source = _write(tmp_path, TITLE + MISSING)
    out = tmp_path / "draft.pptx"
    summary = deck.build(source, out, tmp_path / "sources.csv", draft=True)
    assert summary["missing"] == 2

    from pptx import Presentation
    runs = [run for slide in Presentation(out).slides for shape in slide.shapes
            if shape.has_text_frame for paragraph in shape.text_frame.paragraphs
            for run in paragraph.runs]
    missing = [run for run in runs if run.text.startswith("MISSING:")]
    assert len(missing) == 2
    assert all(str(run.font.color.rgb) == deck.RED for run in missing)
    assert any(run.text == "MISSING:ext.e1.top20.p2003_2026.mean" for run in missing)


def test_main_build_refuses_an_unresolvable_token(tmp_path):
    source = _write(tmp_path, TITLE + MISSING)
    with pytest.raises(deck.TokenError):
        deck.build(source, tmp_path / "deck.pptx", tmp_path / "sources.csv", draft=False)


def test_layout_rule_fails_a_block_that_cannot_fit():
    builder = deck.Deck()
    slide = builder.slide("Overflow", "", "note")
    frame = builder.textbox(slide, 1.0, 1.0, 2.0, 0.20)
    builder.par(frame, [("word " * 200, False)], 20)
    with pytest.raises(deck.LayoutError):
        deck.check_layout(builder.prs)


def test_paper_values_come_from_paper_cells_not_the_pdf():
    source = deck.REGISTRY["paper.t1.top20.w1.employed.mean"]
    assert source.files == ("scripts/paper_cells.json",)
    assert "Table 1 Panel B" in source.selector
