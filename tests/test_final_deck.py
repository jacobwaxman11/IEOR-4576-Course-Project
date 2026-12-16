"""The final deck's contract: every number is a token with a named source.

The deck generator is only trustworthy if a slide cannot show a number that no
repository file produces. These tests pin the token parser and formatter, the
registry's provenance, the title-slide identities, the planned-slide gate and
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
TALK = ROOT / "report" / "final_presentation_8min.md"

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

  [0:05] Notes for the title slide.
"""

NUMBERS = """## Numbers

> The formation window is {{cfg.formation_months}} months and the paper's top-20 mean is {{paper.t1.top20.w1.employed.mean}}.

- A bullet with a formatted token {{cfg.trading_months|num0}} and the same paper mean {{paper.t1.top20.w1.employed.mean|pct2}}
- A bullet with **bold** text

  [0:05] Source: configs/config.yaml and scripts/paper_cells.json.
"""

MISSING = """## Extension

> A not-yet-computed number.

- Top 20 earns {{ext.e1.top20.p2003_2026.mean}} a month
- The break-even spread is {{ext.costs.breakeven_spread_bp}} basis points

  [0:05] Source: the extension result tables.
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
    assert deck.format_value(-0.00001, "pct2") == "0.00%"
    assert deck.format_value(-0.000369, "num4") == "-0.0004"
    assert deck.format_value(12.345, "num1") == "12.3"
    assert deck.format_value(1881.0, "count1") == "1,881"
    assert deck.format_value(4.9, "count1") == "4.9"
    assert deck.format_value(1.23e-07, "sci") == "1.23e-07"
    assert deck.format_value("mlp__00", "text") == "mlp__00"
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
    # The long deck and the talk share a registry but use different appendices.
    used = set()
    for source in (DECK, TALK):
        slides = deck.parse_source(source.read_text(encoding="utf-8"))
        keys = {match[0] for match in deck.TOKEN.findall(_slide_text(slides))}
        assert keys, f"{source.name} has no tokens"
        used.update(keys)
    assert used == set(deck.REGISTRY), (
        f"unregistered tokens: {sorted(used - set(deck.REGISTRY))}; "
        f"unused registry entries: {sorted(set(deck.REGISTRY) - used)}")


def test_extension_tokens_read_tables_not_parquet():
    for key, source in deck.REGISTRY.items():
        assert "parquet" not in source.selector, f"{key} recomputes from a parquet"
        assert "agg=nw_t" not in source.selector, f"{key} recomputes a Newey-West t"


def test_text_token_keeps_a_config_value_as_text():
    value, file, _ = deck.resolve_source(deck.REGISTRY["cfg.train_start"])
    assert value == "1963-07"
    assert file == "configs/config.yaml"


def test_e3_chosen_configuration_comes_from_selection_json():
    selection = ROOT / "results" / "extension" / "e3" / "tables" / "selection.json"
    if not selection.is_file():
        pytest.skip("E3 results are not present")
    import json
    chosen = json.loads(selection.read_text(encoding="utf-8"))["chosen"]
    value, _, _ = deck.resolve_source(deck.REGISTRY["ext.e3.chosen.model"])
    assert value == deck.MODEL_NAMES.get(chosen["model"], chosen["model"])
    _, _, selector = deck.resolve_source(deck.REGISTRY["ext.e3.diff.net_s3.employed.mean"])
    assert chosen["config"] in selector
    assert "{chosen}" not in selector


def test_derived_compare_tokens_agree_with_master():
    master = ROOT / "results" / "extension" / "compare" / "tables" / "master.csv"
    if not master.is_file():
        pytest.skip("comparison results are not present")
    rows = deck._compare_rows()
    n_text, _, _ = deck.resolve_source(deck.REGISTRY["ext.compare.n_series"])
    assert int(n_text) == len(rows)
    names = [deck._series_label(str(series), str(method))
             for series, method, ok in zip(rows["series"], rows["method"], rows["pass"])
             if deck._passed(ok)]
    expected = "none" if not names else (
        names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])
    passing, _, _ = deck.resolve_source(deck.REGISTRY["ext.compare.passing"])
    assert passing == expected


def test_e3_verdict_tokens_match_bootstrap_intervals():
    diff = ROOT / "results" / "extension" / "e3" / "tables" / "difference_vs_distance.csv"
    if not diff.is_file():
        pytest.skip("E3 results are not present")
    import json
    chosen = json.loads(
        (ROOT / "results/extension/e3/tables/selection.json").read_text(encoding="utf-8")
    )["chosen"]["config"]
    frame = deck.pd.read_csv(diff)
    for capital in ("committed", "employed"):
        hit = frame[(frame["method"] == chosen) & (frame["baseline"] == "distance")
                    & (frame["split"] == "test") & (frame["scenario"] == "net_s3")
                    & (frame["portfolio"] == "top20") & (frame["capital"] == capital)]
        assert len(hit) == 1
        low = float(hit.iloc[0]["boot_ci_low"])
        high = float(hit.iloc[0]["boot_ci_high"])
        expected = "excludes zero" if low > 0 or high < 0 else "includes zero"
        value, _, _ = deck.resolve_source(
            deck.REGISTRY[f"ext.e3.diff.net_s3.{capital}.verdict"])
        assert value == expected


def test_e3_validate_margin_matches_validate_scores():
    scores = ROOT / "results" / "extension" / "e3" / "tables" / "validate_scores.csv"
    if not scores.is_file():
        pytest.skip("E3 results are not present")
    import json
    chosen = json.loads(
        (ROOT / "results/extension/e3/tables/selection.json").read_text(encoding="utf-8")
    )["chosen"]["config"]
    frame = deck.pd.read_csv(scores)
    hit = frame[frame["config_name"] == chosen]
    assert len(hit) == 1
    expected = float(hit.iloc[0]["validate_top20_net_sharpe"]) - float(
        frame[frame["config_name"] != chosen]["validate_top20_net_sharpe"].max())
    value, _, _ = deck.resolve_source(deck.REGISTRY["ext.e3.validate.margin"])
    assert value == pytest.approx(expected)


def test_title_slide_has_four_public_team_identities():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    title = next(slide for slide in slides if slide.title.lower() == "title")
    expected = {
        "Jared Cohen (jc6640)", "Jacob Waxman (jw4844)",
        "Eiko Reisz (er3365)", "Hao Wang (hw3150)",
    }
    assert expected <= set(title.bullets)
    assert not any("[Name" in line or "[UNI" in line for line in title.bullets)


def test_committed_presentation_has_the_public_team_identities():
    from pptx import Presentation

    presentation = Presentation(ROOT / "report" / "final_presentation.pptx")
    text = "\n".join(
        shape.text_frame.text
        for slide in presentation.slides
        for shape in slide.shapes
        if shape.has_text_frame
    )
    for identity in (
        "Jared Cohen (jc6640)", "Jacob Waxman (jw4844)",
        "Eiko Reisz (er3365)", "Hao Wang (hw3150)",
    ):
        assert identity in text
    assert "[Name" not in text and "[UNI" not in text


def test_every_source_slide_has_speaker_notes():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    for slide in slides:
        assert slide.notes, f"slide {slide.title!r} has no speaker notes"


def test_main_deck_is_short_and_has_no_skeletons():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    main = [slide for slide in slides if not slide.title.lower().startswith("appendix")]
    appendix = [slide for slide in slides if slide.title.lower().startswith("appendix")]
    assert len(main) == 11
    assert len(appendix) == 5
    assert len(slides) == 16
    assert not any(slide.planned for slide in slides), "no skeleton may remain"
    assert not deck.re.search(r"(?m)^<!-- planned:", DECK.read_text(encoding="utf-8"))
    assert deck.check_target_times(slides) <= deck.MAX_MAIN_SECONDS


def test_every_main_slide_has_a_target_time():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    for slide in slides:
        assert deck.slide_seconds(slide) >= 0, slide.title


def test_target_times_must_be_present_and_fit():
    assert deck.check_target_times(deck.parse_source(
        "## A\n\n> Takeaway.\n\n  [0:30] Note.\n")) == 30
    with pytest.raises(deck.DeckError):
        deck.check_target_times(deck.parse_source(
            "## A\n\n> Takeaway.\n\n  No target time.\n"))
    with pytest.raises(deck.DeckError):
        deck.check_target_times(deck.parse_source(
            "## A\n\n> Takeaway.\n\n  [9:00] Note.\n"))


def test_extension_slides_state_basis_and_cost_scenario():
    slides = deck.parse_source(DECK.read_text(encoding="utf-8"))
    extension = [slide for slide in slides
                 if slide.title.lower().startswith(("extension", "e1", "e2", "e3", "e4",
                                                    "conclusions"))]
    assert len(extension) == 6
    for slide in extension:
        text = _slide_text([slide]).lower()
        assert "employed" in text or "committed" in text, slide.title
        assert "s1" in text or "s3" in text or "gross" in text, slide.title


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


# --------------------------------------------------------------------------- 8-minute talk


def test_talk_follows_the_rubric_order_and_ends_on_conclusions():
    slides = deck.parse_source(TALK.read_text(encoding="utf-8"))
    main = [s.title.lower() for s in slides if not s.title.lower().startswith("appendix")]
    order = ("title", "original paper", "our replication supports", "our replication shows",
             "extension", "extension", "extension results", "extension results",
             "gaps and next steps", "conclusions")
    assert len(main) == len(order), main
    for title, prefix in zip(main, order, strict=True):
        assert title.startswith(prefix), (title, prefix)
    assert not any(slide.planned for slide in slides)
    assert deck.check_target_times(slides) <= deck.MAX_MAIN_SECONDS


def test_talk_uses_only_registered_tokens_and_every_slide_has_notes():
    slides = deck.parse_source(TALK.read_text(encoding="utf-8"))
    used = {match[0] for match in deck.TOKEN.findall(_slide_text(slides))}
    assert used and used <= set(deck.REGISTRY), sorted(used - set(deck.REGISTRY))
    for slide in slides:
        assert slide.notes, f"slide {slide.title!r} has no speaker notes"


def test_replication_appendix_sources(tmp_path, monkeypatch):
    def display(key):
        return deck.resolve_token(key, None, draft=False)["text"]

    assert display("paper.t1.top20.w1.employed.max") == "13.49%"
    assert [display(f"claims.{k}") for k in ("numeric", "substance", "partial", "failed")] == [
        "5", "15", "3", "1"]
    monkeypatch.setattr(deck, "ROOT", tmp_path)
    (tmp_path / deck.T1_RESULTS).parent.mkdir(parents=True)
    (tmp_path / deck.T1_RESULTS).write_text(
        "panel,A,B\nportfolio,top20,top20\nmax,0.12,0.08\n", encoding="utf-8")
    (tmp_path / deck.ST_REV).write_text(
        "statistic,top20\nfull_intercept,0.0091\nfull_t_intercept,8.22\n", encoding="utf-8")
    assert display("rep.t1.top20.w1.employed.max") == "8.00%"
    assert display("rep.st_rev.top20.alpha") == "0.91%"
    assert display("rep.st_rev.top20.t_alpha") == "8.22"


def test_talk_opening_builds_without_experiment_outputs(tmp_path):
    source = tmp_path / "opening.md"
    source.write_text(TALK.read_text(encoding="utf-8").split("## Our replication shows")[0],
                      encoding="utf-8")
    summary = deck.build(source, tmp_path / "opening.pptx", tmp_path / "sources.csv")
    assert summary["main"] == 3 and summary["missing"] == 0


def test_committed_talk_replication_comparison():
    from pptx import Presentation

    talk = Presentation(TALK.with_suffix(".pptx"))
    slides = deck.parse_source(TALK.read_text(encoding="utf-8"))
    assert len(talk.slides) == len(slides)
    for i in (2, 3):
        page = talk.slides[i]
        assert page.notes_slide.notes_text_frame.text.startswith(slides[i].notes[0].split()[0])
        assert slides[i].title in [shape.text for shape in page.shapes if shape.has_text_frame]
    main = talk.slides[3]
    # The edited PowerPoint has a chart. The Markdown build uses the same values in a table.
    chart = next((shape.chart for shape in main.shapes if shape.has_chart), None)
    if chart is not None:
        assert [series.name for series in chart.series] == ["Paper", "Replication"]
    for i, row in enumerate(("pre", "post")):
        paper = deck.resolve_token(f"paper.t8.{row}.mean", None, draft=False)["text"]
        if chart is not None:
            assert chart.series[0].values[i] == pytest.approx(float(paper.rstrip("%")) / 100)
        else:
            table = next(shape.table for shape in main.shapes if shape.has_table)
            assert table.cell(i + 3, 1).text == paper
    qa_slides = [slide for slide in slides if slide.title.startswith("Appendix A")]
    qa_pages = list(talk.slides)[-len(qa_slides):]
    assert len(qa_slides) == 5
    for number, (slide, page) in enumerate(zip(qa_slides, qa_pages, strict=True), 1):
        assert slide.title.startswith(f"Appendix A{number} · ")
        title = slide.title.split(" · ")[-1]
        assert any(shape.has_text_frame and shape.text.endswith(title)
                   for shape in page.shapes)


def test_talk_builds_with_a_separate_audit(tmp_path):
    # The full integration build requires the untracked experiment outputs.
    if not (ROOT / deck.MASTER).is_file():
        pytest.skip("run the extension comparison before rebuilding the entire talk")
    out = tmp_path / "talk.pptx"
    audit = tmp_path / "sources_talk.csv"
    summary = deck.build(TALK, out, audit)
    assert summary["main"] == 10 and summary["missing"] == 0
    assert out.exists() and audit.exists()
