# Verification scope — Studio 2.1.0

Run `python3 -B -m unittest discover -s tests` from the collection root (Python 3.10+, Node.js, Pillow and DejaVu Sans for the complete run). The release run passed 76 tests. Build the [gallery](gallery.py) with `python3 -IB docs/gallery.py > gallery.html`.

Offline Chromium 154: 587 assertions across 13 documents, including nine gallery experiences, separate fallback and custom inputs, reflow at 320–1280 CSS pixels, keyboard interactions, reduced motion, print generation and a no-script text check. No unexpected web requests or browser errors were observed. 150 beacon combinations are **inside** these counts, not additional tests. This was not a physical-device, screen-reader or human learning study.

Reproduce the distinctive checks:

1. On the [night watch](../skills/native-operator-interaction/references/beacon.md), reveal the harbour and switch between boats and signals. Compare 4/5 with 4/8; remove two false alarms. Now compare 4/5 with 4/6. Switch levels without changing those counts and try the other task. The expert level opens directly. For the six-call limit, exactly two states pass: five true alerts with zero or one false one.
2. Compare the envelopes: both weights round to 77.0% but the leading word changes. In the mixture experiment 4.60% vs 8.40% becomes 7% vs 6% after equalising the mix. Reset both lessons.
3. Switch perspectives on a linked calculation without changing the result. Change the playback speed, pause, step and disable motion. Switch the system motion preference in both directions. No animation should be required for access to a value.
4. Open all nine experiences. Use the direct link from night watch to camera inspection, then return to the catalogue. Test the inspection example below.

## Earlier verification — Studio 2.0.0

The following checks refer to the local build, not a production deployment or a human learning study.

- From the collection root run `python3 -B -m unittest discover -s tests -v`. For the complete set of 74 tests use Python 3.10+, Node.js, Pillow and DejaVu Sans. Check for skipped tests when reproducing elsewhere.
- Build the [gallery](gallery.py) with `python3 -IB docs/gallery.py > gallery.html`. In an offline Chromium 154 context, all eight experiences opened and returned focus to their cards. Across 12 documents, 305 assertions covered interaction, layout at 320–1280 CSS pixels, print output and a separate no-script text check. No unexpected requests or browser errors were observed. These are not physical-device or screen-reader tests.
- [Regional data](../skills/native-operator-interaction/references/region.md): four datasets, 404 states compared against a separate calculation, 324 observations available without scripts. These counts describe a different test, not additional interface assertions. Check that selecting a town works both from the map and from the list.
- [Inspection data](../skills/native-operator-interaction/references/quality.md): compare 95 of 590 signals with 95 of 100 defects, then try zero signals. An undefined rate must not leave the old result visible. A threshold of 95.000001 is not satisfied by 95.
- [Geometry](../skills/native-operator-interaction/references/shape.md): two 140-triangle rigid exports and two GLB files with 2 and 31 joints opened locally. Selection and rotation changed the drawing. No animation playback is implied. The external test exports are not shipped with the skill.
- [Movie](MOVIE.md): five synthetic scenarios, both orientations, 873 frames each at 20 fps. Timing is approximate by phrase, not word alignment. Check captions and spoken content separately from container metadata. The browser voice button needs a local Russian voice; the test browser used the text fallback.

Client discovery, formal installation approval, publication, accessibility certification and comparative human effectiveness are separate from these checks.

## Historical scope — v0.2.0

[Overview](../README.md) · [Research limits](RESEARCH.md)

Test date: 2026-11-14. Initial experimental release; technical behavior is separate from human benefit.

The synthetic HTML example tested has SHA-256 `2f1bc37e6f8c2705054239c5f0d8dbd85e79fff06eaf7866cbf567873ccade70`. Its downloaded copy matched the source byte-for-byte.

## Observed technical checks

- Eight dependency-free Python static tests passed: metadata, license preservation, allowed files, public-package boundaries, local links, release identity and HTML structure.
- Existing Chromium via Playwright: 1280, 760, 390 and 320 CSS-pixel layouts had no page-level horizontal overflow. The main diagram becomes stacked HTML at narrow widths; labels remain 18 CSS pixels.
- Numeric values 0 and 12 produced the expected remaining count. Values 13, -1, 1.5 and empty input displayed an error without replacing the last valid result; recovery and reset worked.
- Keyboard ArrowRight synchronized slider and numeric input. All three message choices retained the synthetic-example and no-authorization prefix.
- Reduced-motion preference was recognized. CSS zoom at 200% had no page-level overflow; this does **not** certify browser-toolbar zoom behavior.
- With HTTP/S requests blocked, the locally opened downloaded file remained interactive and made no HTTP/S requests. With JavaScript disabled, the core explanation and static baseline remained readable; native disclosure opened.
- Print emulation retained a nondefault result (7 of 12) and its limitation. A PDF was exported; export alone is not full pagination or print conformance.
- No page errors were observed during the recorded control test.

- The frozen example's selected responsive, numeric-validation, keyboard, draft-prefix, offline and no-JavaScript behaviors were independently reproduced. The independent checker matched the exact HTML hash above.
- The smaller secondary bar-chart label scales to about 11 CSS pixels at 320px; normal-size adjacent text repeats the count. The exported PDF retained the selected result and caveats, but split a nested explanation across pages and was untagged. It is not an accessible-PDF certification.
- Two offline security scanners and structural inspection passed for the installable portable skill with no findings. This is a bounded scan, not proof of safety in every future generated report.

## What these checks do not establish

No human comprehension, transfer, decision-quality or comparative study was performed. No full screen-reader audit, cross-engine audit, WCAG conformance certification or all-client trigger/delivery benchmark is claimed. Attractive presentation and successful structural/security checks are not measurements of teaching quality.

Installation in one environment is not a compatibility promise for another. Verify the actual client, version and intended output. The evaluation reference proposes a protocol; it is not a report of completed experiments.

The preparation included an independent source review which identified and prompted corrections to mobile readability, URL handling guidance, video safeguards and source-retrieval qualifications. This is distinct from a complete product or privacy audit. Host-specific evidence and private deployment records are intentionally excluded from this public collection.
