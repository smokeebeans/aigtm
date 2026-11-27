# Data Breach Response Policy

Version 2026-11-27 · Draft for review by qualified counsel

## Roles
- **Incident lead**: [name, EvolvWorks] · Deputy: [name]
- **Privacy / legal**: [name or external counsel]
- **Technical**: [engineer on call]

## Steps and clocks
1. **Detect and log** (hour 0): anyone who suspects a breach tells the incident lead at once. Open an incident record (time, what is known).
2. **Contain** (within 4 hours): revoke sessions and credentials, rotate API keys and SMTP passwords, disable affected links or features, preserve logs.
3. **Assess** (within 24 hours): what data, whose, how many people, likely harm. Use the audit log and hosting logs.
4. **Notify clients** (within 48 hours) where EvolvWorks is processor, with the information they need for their own notifications.
5. **Notify regulators** where EvolvWorks is controller:
   - UK ICO: within **72 hours** of awareness if there is a risk to individuals.
   - Singapore PDPC: assess within **30 days**; notify within **3 calendar days** of assessing it as notifiable (significant harm, or 500+ individuals).
   - US: state breach laws (all 50 states) — notice to affected residents "without unreasonable delay" (often 30–60 days) and to attorneys general where thresholds are met.
6. **Notify individuals** where required (high risk / significant harm), in plain language with steps they can take.
7. **Review** (within 2 weeks): root cause, fixes, policy updates; record in the breach register even if not notifiable.

## Tools in the Platform
Audit log export, session revocation (password reset), member removal, link withdrawal (shared previews), email settings removal, workspace-level data export.
