# Smart Hospital Platform: screenshots

**GitHub repository:** https://github.com/arjungoyal9036/smart-hospital

All screens captured from the running platform with synthetic data only (`scripts/screenshots.py`, no browser console errors). AI output is decision support; clinicians approve.

## 1. Sign-in

### Login
Persona sign-in: one click per role; synthetic-data and decision-support notice.

![login](screenshots/login.png)

## 2. Patient

### Patient Assistant
AI Concierge chat: books only after explicit confirmation; refuses to diagnose.

![patient-assistant](screenshots/patient-assistant.png)

### Patient Appointments
Upcoming visits and history.

![patient-appointments](screenshots/patient-appointments.png)

### Patient Results
Results released only after doctor review, with AI explanation.

![patient-results](screenshots/patient-results.png)

### Patient Bills
Bills with 'Explain this bill' (Billing Agent) and PDF download.

![patient-bills](screenshots/patient-bills.png)

### Patient Inbox
Notifications (mock SMS / e-mail).

![patient-inbox](screenshots/patient-inbox.png)

### Patient Prefs
Consent-based assistant memory (non-clinical preferences only).

![patient-prefs](screenshots/patient-prefs.png)

## 3. Reception

### Reception Desk
Front desk: today's appointments, check-in, registration, booking for patients.

![reception-desk](screenshots/reception-desk.png)

## 4. Nursing

### Nurse Triage
Triage Agent suggestion with urgency, department and cited protocol; red flags escalate to a human.

![nurse-triage](screenshots/nurse-triage.png)

### Nurse Beds
Bed board: occupancy per ward, admit / transfer / discharge.

![nurse-beds](screenshots/nurse-beds.png)

### Nurse Encounters
Open encounters and vitals.

![nurse-encounters](screenshots/nurse-encounters.png)

## 5. Doctor

### Doctor Worklist
Worklist with KPI tiles and instant table filter.

![doctor-worklist](screenshots/doctor-worklist.png)

### Doctor Critical
Critical lab values paged by the Lab Results Agent; acknowledge within 15 min.

![doctor-critical](screenshots/doctor-critical.png)

### Doctor Approvals
Human approval inbox for AI drafts (edit, approve or reject with reason).

![doctor-approvals](screenshots/doctor-approvals.png)

### Doctor Inpatients
Inpatients and the automated discharge chain.

![doctor-inpatients](screenshots/doctor-inpatients.png)

## 6. Lab, pharmacy and billing

### Lab Orders
Lab orders, sample collection and result release.

![lab-orders](screenshots/lab-orders.png)

### Pharmacist Queue
Pharmacy verification: Safety Agent warnings with knowledge-base sources; override needs a reason.

![pharmacist-queue](screenshots/pharmacist-queue.png)

### Pharmacist Stock
Live stock and reorder levels.

![pharmacist-stock](screenshots/pharmacist-stock.png)

### Billing Billing
Invoices built from charge events; explain and claim pre-check.

![billing-billing](screenshots/billing-billing.png)

### Billing Claims
Claims pre-checked by the Billing & Insurance Agent.

![billing-claims](screenshots/billing-claims.png)

## 7. Administrator

### Admin Brief
Operations brief: every figure linked to its source query.

![admin-brief](screenshots/admin-brief.png)

### Admin Clinical
Clinical dashboard.

![admin-clinical](screenshots/admin-clinical.png)

### Admin Agents
AI agents discovered live from their A2A cards.

![admin-agents](screenshots/admin-agents.png)

## 8. SRE mission control (monitoring and observability)

### Sre Overview
Overview: requests, failure rate, p95, active alerts.

![sre-overview](screenshots/sre-overview.png)

### Sre D1
D1 Service health.

![sre-d1](screenshots/sre-d1.png)

### Sre D2
D2 Performance.

![sre-d2](screenshots/sre-d2.png)

### Sre D3
D3 Clinical operations.

![sre-d3](screenshots/sre-d3.png)

### Sre D4
D4 Events and messaging.

![sre-d4](screenshots/sre-d4.png)

### Sre D5
D5 AI agents and LLM.

![sre-d5](screenshots/sre-d5.png)

### Sre D6
D6 Security and audit.

![sre-d6](screenshots/sre-d6.png)

### Sre Traces
Distributed traces.

![sre-traces](screenshots/sre-traces.png)

### Sre Trace Waterfall
Trace waterfall across gateway, services and agents.

![sre-trace-waterfall](screenshots/sre-trace-waterfall.png)

### Sre Map
Application map.

![sre-map](screenshots/sre-map.png)

### Sre Logs
Structured logs with correlation-id search.

![sre-logs](screenshots/sre-logs.png)

### Sre Alerts
Alerts and acknowledgement.

![sre-alerts](screenshots/sre-alerts.png)

### Sre Slo
SLOs and error budgets.

![sre-slo](screenshots/sre-slo.png)

### Sre Chaos
Chaos and drill controls.

![sre-chaos](screenshots/sre-chaos.png)
