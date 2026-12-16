# Visual explanations · Native ML

[3Blue1Brown](https://www.3blue1brown.com/about) is an inspiration, not a prescribed formula. Before giving a rule, isolate one change. Draw a queue, compare two states, then let the reader predict a third. The 3-White/1-Gray pattern is our teaching heuristic, not a Microsoft standard.

[Microsoft Power BI dashboard design](https://learn.microsoft.com/en-us/power-bi/create-reports/service-dashboards-design-tips): design for the audience, put the decision first, avoid 3D decoration, use consistent scales and remove irrelevant metrics. [Accessibility](https://learn.microsoft.com/en-us/power-bi/create-reports/desktop-accessibility-creating-reports): include text values, keyboard controls and non-color cues. This is an adaptation, not a Power BI dependency.

## Renderer contract

Python 3.9+ standard library. Read [sample data](../assets/queue.txt) and compare [rendered output](../assets/queue.html). Use UTF-8 JSON with lang, result, source and limit. Add steps (pairs of label and explanation), rows (2–16 labelled finite nonnegative numbers, caption and common unit), or both. Optional anchors (three strings) and concept; checks are question/answer pairs. Do not mix units. For signed data use an explicitly labelled diverging axis or table instead. Keep assumptions visible. Numbers and prose are supplied, not inferred or fact-checked by the renderer.

## Text-only fallback

10 arrive → 8 served → 2 remain after minute one. At balanced rates a backlog persists. This assumes steady arrivals and service. If a reader cannot answer what happens next, redraw the transition rather than adding jargon.
