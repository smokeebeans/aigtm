# International Data Transfer Documentation

Version 2026-11-27 · Draft for review by qualified counsel

## Data map
- **Primary storage**: India (Google Cloud, Mumbai region asia-south1). Traffic enters through Google's global edge (load balancer and CDN).
- **Outbound transfers**: United States (Anthropic, OpenAI, SendGrid, Google) for AI processing and email delivery.
- **Access**: EvolvWorks staff (India / Singapore / UK as applicable) and client RMs access the Platform remotely.

## UK (UK GDPR Chapter V)
- India has no UK adequacy decision, so UK personal data hosted in India needs an appropriate safeguard: the **UK International Data Transfer Agreement (IDTA)** or the **UK Addendum to the EU SCCs** between the UK exporter (client or EvolvWorks UK entity) and EvolvWorks / Google Cloud.
- US transfers: the **UK–US Data Bridge** where the recipient is certified to the Data Privacy Framework UK Extension; otherwise the IDTA / Addendum.
- A **Transfer Risk Assessment** (TRA) is recorded for each destination (template below).

## Singapore (PDPA s.26 Transfer Limitation Obligation)
- Transfers out of Singapore are made only to recipients bound by legally enforceable obligations giving comparable protection: contractual clauses (DPA + vendor DPAs), or vendor certification (APEC CBPR / PRP where held).

## United States
- No general transfer restriction; CCPA/CPRA requires service-provider contracts (in place via the DPA).

## Transfer Risk Assessment template
| Destination | Recipient | Data | Safeguard | Government access risk | Supplementary measures | Conclusion |
|---|---|---|---|---|---|---|
| US | Anthropic | Business text, contact names/titles | SCCs + UK Addendum / DPF | Moderate (FISA 702) | TLS, data minimisation, no special category data, no training use | Acceptable |
| US | SendGrid | RM email + content | SCCs + UK Addendum / DPF | Moderate | TLS, minimal content | Acceptable |
| India | Google Cloud (Mumbai) | All Platform data | IDTA / Addendum; Google Cloud DPA | Low to moderate | Encryption at rest and in transit, access control, audit logs | Acceptable |
