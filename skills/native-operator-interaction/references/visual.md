# Visual explanations · Native ML

[3Blue1Brown](https://www.3blue1brown.com/about) is an inspiration, not a prescribed formula. Before giving a rule, isolate one change. Draw a queue, compare two states, then let the reader predict a third. The 3-White/1-Gray pattern is our teaching heuristic, not a Microsoft standard.

[Microsoft Power BI dashboard design](https://learn.microsoft.com/en-us/power-bi/create-reports/service-dashboards-design-tips): design for the audience, put the decision first, avoid 3D decoration, use consistent scales and remove irrelevant metrics. [Accessibility](https://learn.microsoft.com/en-us/power-bi/create-reports/desktop-accessibility-creating-reports): include text values, keyboard controls and non-color cues. This is an adaptation, not a Power BI dependency.

## Renderer contract

Python 3.9+ standard library. Read [sample data](../assets/queue.json) and compare [rendered output](../assets/queue.html). Use UTF-8 JSON with lang, result, source and limit. Add steps (pairs of label and explanation), rows (2–16 labelled finite nonnegative numbers, caption and common unit), or both. Optional anchors (three strings) and concept; checks are question/answer pairs. Do not mix units. For signed data use an explicitly labelled diverging axis or table instead. Keep assumptions visible. Numbers and prose are supplied, not inferred or fact-checked by the renderer.

## Text-only fallback

10 arrive → 8 served → 2 remain after minute one. At balanced rates a backlog persists. This assumes steady arrivals and service. If a reader cannot answer what happens next, redraw the transition rather than adding jargon.

## From picture to understanding

[3Blue1Brown](https://www.3blue1brown.com/about) uses visual reasoning; [Manim](https://github.com/3b1b/manim) is an animation engine. This original browser implementation needs neither Manim nor a video service. Keep the identities, scales and units stable across frames. Draw attention to one changing relationship at a time. Avoid unsupported retention percentages.

1. Name the decision. For an overloaded help desk ask whether matching incoming requests is enough to clear the backlog. A ticket is a customer, a worker is a cashier, the backlog is the waiting line. Unlike shoppers, tickets may have priorities.
2. Compare two alternatives from identical starting conditions. Eight waiting, ten arrivals per minute: serving ten leaves eight; serving twelve leaves six, then four, two and zero. State the assumed constant rates. Verify the floor at zero. Ask what happens if arrivals rise. Avoid extrapolating beyond assumptions.
3. For non-numeric topics, let the reader choose a branch with `checks`: a green local test is like a rehearsal, not proof the audience heard the show. Draw rehearsal → live sound check → audience confirmation. Reveal what each test does not establish. No invented measurements.
4. Keep a plain-language first layer; disclose arithmetic, evidence and caveats on demand. Provide a usable static table without scripting. Use the same high-contrast shapes and direct labels, not just color. No autoplay. Check keyboard navigation, pause, replay and narrow screens.

`lab` accepts question, analogy, rule, axis, unit, two names and 2–61 equally spaced frames `[label, valueA, valueB, explanation]` with nonnegative quantities in one unit. Input is data, never code. Use [the complete example](../assets/garden.json). Supply localized text; controls are Russian or English. Use a different representation for irregular intervals. Save the result and send it as a file, with a short chat takeaway.
