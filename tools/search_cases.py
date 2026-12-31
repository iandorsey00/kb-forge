"""Independently fictional source text and separate search judgments for Step 103."""

SOURCES = [
    ("Rain garden controller", "Valve interlock", "The siphon relay trips when the basin floats disagree.", "siphon relay", "basin floats"),
    ("Museum textile frame", "Tension inspection", "Measure selvedge sag before adjusting the linen roller.", "selvedge sag", "linen roller"),
    ("Ice rink resurfacer", "Blade inspection", "The zirconium scraper uses a felt shim under the heel.", "zirconium scraper", "felt shim"),
    ("Map digitizing station", "Scanner calibration", "Use the vellum wedge to detect carriage skew.", "vellum wedge", "carriage skew"),
    ("Soap curing cabinet", "Humidity alarm", "Silica cartridge saturation appears as code SD-47.", "silica cartridge", "SD-47"),
    ("Compost weighbridge", "Load cell settling", "Watch the tare triangle during bridge settling.", "tare triangle", "bridge settling"),
    ("Dairy sample carousel", "Optical blank", "A cream meniscus can obstruct the photodiode well.", "cream meniscus", "photodiode well"),
    ("Bike spoke jig", "Rim centering", "Reverse the dishing pin for offset rims.", "dishing pin", "offset rims"),
    ("Aquarium quarantine rack", "Drain inspection", "Use a prism gauge to inspect the overflow comb.", "prism gauge", "overflow comb"),
    ("Ceramics kiln monitor", "Cold-junction check", "A cobalt sleeve protects the reference junction.", "cobalt sleeve", "reference junction"),
    ("Archive binding press", "Cradle inspection", "Check the brass fulcrum with the folded reference leaf.", "brass fulcrum", "reference leaf"),
    ("Weather balloon reel", "Line payout", "A nylon keeper prevents a telescoped spool.", "nylon keeper", "telescoped spool"),
    ("Planetarium seat controller", "Position feedback", "Set detent hysteresis before the azimuth rehearsal.", "detent hysteresis", "azimuth rehearsal"),
    ("Fungible token sorter", "Bin verification", "The plastic slug detector reads a violet test disk.", "plastic slug detector", "violet test disk"),
    ("Orchard net winch", "Limit switch check", "Inspect the apricot side's overtravel vane.", "overtravel vane", "apricot side"),
    ("Bakery flour counter", "Air purge", "Inspect the cyclonic inlet and the bran sightglass.", "cyclonic inlet", "bran sightglass"),
    ("Shoreline current meter", "Survey setup", "Use a drift pennant to audit the fluorometer mount.", "drift pennant", "fluorometer mount"),
    ("Cardboard slitter", "Fence settings", "A wax alignment stub fits the outfeed saddle.", "wax alignment stub", "outfeed saddle"),
    ("Puppet theater dimmer", "Cue diagnostics", "A ghost fade indicates a stale marionette cue.", "ghost fade", "marionette cue"),
    ("Seedling mist bench", "Media check", "Capillary mat shrinkage is visible at the wick seam.", "capillary mat", "wick seam"),
    ("Tunnel geology cart", "Sample numbering", "Tag each basalt core with the chainage wheel index.", "basalt core", "chainage wheel"),
    ("Bird band reader", "Antenna inspection", "Check the ferrite perch after a split ring read.", "ferrite perch", "split ring"),
    ("Marsh boardwalk gate", "Manual hold", "Leave the marsh latch unloaded during frost heave.", "marsh latch", "frost heave"),
    ("Violin humidity case", "Logger setup", "The spruce witness strip sits behind the rosette clip.", "spruce witness strip", "rosette clip"),
    ("温室遮光系统", "限位检查", "若遮光幕偏斜，检查滑轮轴销。", "遮光幕偏斜", "滑轮轴销"),
    ("冷库包装线", "光电传感器设置", "在保温门关闭后，调整 sensor bias 并检查触发延迟。", "如何调整 sensor bias？", "触发延迟"),
    ("船坞量尺", "潮位校准", "当潮位标尺卡滞时，清除导轨盐渍。", "潮位标尺", "导轨盐渍"),
    ("展柜除湿装置", "过滤器维护", "石英干燥珠变色时，检查回风格栅。", "石英干燥珠", "回风格栅"),
    ("纸张裁切定位仪", "切刀校准", "检查标记点漂移并记录 fiducial offset。", "标记点漂移", "fiducial offset"),
    ("公交站牌测试台", "显示面板检查", "出现反光条纹时检查排线锁扣。", "反光条纹", "排线锁扣"),
]

REPEATED = """## Station check

1. Check the **Pulse**Latch [1].
   - Keep the guard closed.

## Station check

7. Check the **Pulse**Latch [1].
   - Verify the amber cassette before releasing the latch.

## Timing limits

| Method | Limit | Condition |
|---|---|---|
| Spruce test | 4 ms | When dry |
| Copper test | 8 ms | Only when wet |

Watch the [service note](https://example.invalid/note) and the `TX-7` indicator.
This guide excludes RV-21S. RV-21 was tested at 50 Hz for 20 minutes.

<script>alert("untrusted")</script>
"""


def definitions(distractors=0):
    from kbforge.repository import article_source

    cases = []
    content = {}
    for i, (title, heading, body, *queries) in enumerate(SOURCES, 1):
        ident = f"LAB-{i:04}"
        lang = "en-US" if i <= 24 else "zh-CN"
        meta = dict(id=ident, language=lang, title=title, revision=1, status="published", type="guide")
        content[(ident, lang)] = article_source(meta, f"## {heading}\n\n{body}\n")
        cases.extend(dict(name=f"fictional-{i}-{j}", question=q, article=ident, language=lang,
                          heading=heading, excerpt=body) for j, q in enumerate(queries, 1))

    for i, title, status, body, products in (
        (31, "Latch inspection field manual", "published", REPEATED, ["RV-21"]),
        (32, "Cistern telemetry RV-21S", "published",
         "## Radio pairing\n\nRV-21S uses a birch telemetry puck (alias: Rainclip).\n", ["RV-21S"]),
        (33, "Undelivered bench memo", "draft", "## Private draft\n\nUnapproved pumice relay.\n", []),
        (34, "Obsolete dial card", "retired", "Retired frosted glow dial.\n", []),
    ):
        ident = f"LAB-{i:04}"
        content[(ident, "en-US")] = article_source(
            dict(id=ident, language="en-US", title=title, revision=1, status=status, type="guide", products=products), body)
    cases.extend([
        dict(name="identifier", question="lab–0031", article="LAB-0031", language="en-US"),
        dict(name="exclusion", question="RV-21S", article="LAB-0032", language="en-US"),
        dict(name="alias", question="Rainclip", article="LAB-0032", language="en-US",
             heading="Radio pairing", excerpt="RV-21S uses a birch telemetry puck (alias: Rainclip)."),
        dict(name="no-evidence", question="xyzzympqrst", empty=True),
        dict(name="no-draft", question="pumice", empty=True),
        dict(name="no-retired", question="frosted glow dial", empty=True),
    ])
    for n in range(distractors):
        ident = f"FILL-{n + 1:05}"
        content[(ident, "en-US")] = article_source(
            dict(id=ident, language="en-US", title=f"Practice inventory {n + 1}", revision=1,
                 status="published", type="guide"),
            f"## Inventory log\n\nThe amber shipping widget is stored in practice bin {n + 1}.\n")
    return content, cases


def fixture(repo, distractors=0):
    definitions_by_edition, cases = definitions(distractors)
    for (identifier, language), content in definitions_by_edition.items():
        path = repo.article_path(identifier, language)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return cases
