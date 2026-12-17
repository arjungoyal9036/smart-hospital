collection: billing
title: Tariff and insurance claim rules (synthetic)

## TARIFF Tariff codes
CON-OPD outpatient consultation (INR 400 general medicine, INR 600 specialist). CON-IPD inpatient doctor round (INR 800). LAB-<test> laboratory test at the catalogue price. MED-<drug> medicine at unit price times quantity. BED-<ward> bed charge per day at the ward rate (General INR 2500, ICU INR 12000, Paediatric INR 3000, Maternity INR 3500).

## CLM-001 Insurance policy on file
A claim can be submitted only if an insurance policy is recorded for the patient.

## CLM-002 Approved discharge summary
Inpatient (IPD) claims require a discharge summary approved by the treating doctor.

## CLM-004 Treating doctor line
Insurers expect at least one consultation or doctor round line on the invoice.

## CLM-005 Duplicate codes
The same non-medicine code billed more than once must be justified or merged.

## CLM-006 Tariff code required
Every invoice line must carry a tariff code.

## CLM-007 Long stays
Stays longer than 30 days need pre-authorisation.

## CLM-008 High value claims
Claims above INR 2,00,000 need pre-authorisation before submission.
