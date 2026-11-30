# Sub-processors and Third-party Data Sharing

Version 2026-11-27 · We give clients 30 days' notice before adding or changing a sub-processor.

| Provider | Purpose | Data involved | Location | Transfer safeguard |
|---|---|---|---|---|
| Google LLC (Google Cloud) | Application hosting (Cloud Run), database (Cloud SQL), backups, logs, global load balancer and CDN | All Platform data | Mumbai, India (asia-south1); global edge for traffic | Google Cloud Data Processing Addendum with SCCs / UK Addendum |
| Render Services, Inc. (until migration completes) | Previous hosting | All Platform data | Singapore | Render DPA; data deleted after migration |
| Anthropic PBC | AI analysis and drafting (Claude) | Business news text, company facts, contact names and titles when drafting outreach | United States | Anthropic commercial terms + DPA with SCCs; API data not used for training |
| OpenAI, L.L.C. | Fallback AI provider (only if enabled) | As above | United States | OpenAI DPA with SCCs; API data not used for training |
| Twilio SendGrid (planned) | Delivering emails to RMs | RM name, email, email content | United States | Twilio DPA with SCCs / UK Addendum |
| Google (Gmail, used manually by EvolvWorks staff) | Sending RM emails until in-app sending is enabled | RM email address, email content | US / global | Google Workspace DPA |
| Client-configured webhooks / CRM | Forwarding approved items to the client's own systems | As configured by the client | Client's choice | Client's responsibility |

**Not sub-processors** (no personal data sent): Google News RSS and public websites (pages are fetched to read public news); GitHub (source code only).

We do not sell personal data or share it for targeted advertising.
