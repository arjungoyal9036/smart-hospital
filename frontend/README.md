# Web UI: CityCare workspace

The web front end is served by the gateway at `/` locally and at `https://<apim>/app/` in Azure. It is plain HTML, CSS and
JavaScript with no build step, framework or external fonts, so it works offline and inside a container. Icons are inline SVG.

## Design idea
A calm clinical workspace that people can scan in a few seconds between patients. Each screen follows the same pattern:
a page header, a row of KPI tiles for the numbers that matter in that role, then the work itself (queues, tables, the
encounter sheet). Colour roles are fixed, so meaning never depends on decoration:

| Colour | Meaning |
|---|---|
| Teal | primary actions, the CityCare mark, navigation |
| Red | alerts, red flags, critical values, allergies |
| **Violet** | **anything AI-generated**: drafts, suggestions, explanations, the assistant, agent cards |
| Status palette (good / warning / serious / critical) | always shown with an icon **and** a label, never colour alone |

Light and dark themes are both supported (toggle in the top bar, remembered per browser); the SRE console starts in dark.

## UX details
- **Fast by design:** no blur, fixed backgrounds or endless animations (they force full-page repaints on machines without
  a GPU). Screens you revisit render instantly from a 60-second navigation cache and refresh quietly in the background,
  repainting only if data changed and you are not typing. Any write (book, approve, dispense…) clears the cache.
  A skeleton appears only when a load takes longer than 180 ms.
- **Command palette:** `Ctrl+K` jumps to any screen or action. `/` focuses the filter of the table on screen.
- **Filterable tables:** every table with more than six rows gets an instant text filter, kept across live refreshes.
- **Busy buttons:** an action button shows a spinner and cannot be double-clicked while it runs.
- **Patient context:** the encounter sheet opens with a patient banner, allergy pills and vitals tiles that turn red when a
  value is out of range.
- `prefers-reduced-motion` turns off all motion.

## Screens by role
| Role | Screens |
|---|---|
| Login | persona cards grouped by Patients / Care team / Operations (one click signs in as the demo user), username/password form, synthetic-data and decision-support notice |
| Patient | Assistant chat (slot options as buttons, explicit Yes/No confirmation, citations), Appointments, Results (released explanations only), Bills (Explain / PDF), Inbox, Preferences (agent long-term memory) |
| Reception | Front desk: register, search slots, book, check in, walk-ins |
| Nurse | Triage with the Triage Agent (urgency badge, red-flag banner, cited protocol), Bed board, Encounters / vitals |
| Doctor | Worklist and encounter sheet (diagnosis, orders, prescriptions, AI summary draft), Critical results (acknowledge), Approvals inbox (edit then approve or reject with reason), Inpatients (discharge workflow) |
| Lab / Pharmacist / Billing | Lab orders and result entry; Pharmacy queue with the safety review and stock; Invoices and Claims (pre-check, approve submission) |
| Administrator | Operations brief (every figure with its source), Clinical dashboard, Agent registry (cards, autonomy level, skills) |
| SRE | Mission control: Overview, D1-D6 dashboards, Traces + waterfall, App map, Logs (correlation-id search), Alerts (acknowledge), SLOs and drills, Chaos (stop / start / restart components) |

## Charts
`charts.js` draws SVG line and bar charts with a crosshair tooltip, a legend, a table view toggle and an "Other" series for
more than four lines. The categorical palette was checked for colour-vision deficiency with a palette validator.

## Behaviour worth knowing
- Every API error shows its **correlation id**, so a user can quote it and the SRE can find the trace.
- A 401 response signs the user out. Roles only see their own navigation; the server enforces access in any case.
- `API_BASE` switches between `/api/<api>` (local gateway) and `/<api>` (behind APIM at `/app/`).
