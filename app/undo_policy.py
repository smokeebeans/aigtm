"""Plain-language names for actions in Activity & undo, and which actions can be undone.

Every write to records or settings is journaled (see db.py), so most actions can be undone.
Actions that send messages outside the app are still undone in the app, with a note that the message itself
cannot be recalled. Deletions and privacy actions are not journaled, so they are marked as not undoable.
"""
import re
from urllib.parse import quote

EXTERNAL = "external"   # the app record can be restored, but a message or link already sent cannot be recalled
BLOCKED = "blocked"     # cannot be undone, with the reason shown to the user

NOT_UNDOABLE = "This cannot be undone here."

# (method, path pattern, label or label-builder, policy, note)
RULES = [
    ("POST", r"/api/workspaces", "Created a workspace", BLOCKED, "Creating a workspace cannot be undone here. Delete it from the workspace list instead."),
    ("DELETE", r"/api/workspaces/[^/]+", "Deleted a workspace", BLOCKED, "Deleting a workspace removes its data and cannot be undone."),
    ("POST", r"/api/workspaces/reset", "Reset a workspace", BLOCKED, "Resetting a workspace removes its records and cannot be undone."),
    ("PUT", r"/api/config", "Saved workspace settings", None, None),
    ("POST", r"/api/setup/assistant", "Set up the workspace with the assistant", None, None),
    ("PATCH", r"/api/records/([^/]+)/[^/]+", lambda m: "Edited %s" % m.group(1), None, None),
    ("DELETE", r"/api/records/([^/]+)/[^/]+", lambda m: "Deleted %s" % m.group(1), None, None),
    ("POST", r"/api/scan", "Started a signal scan", None, None),
    ("PUT", r"/api/scan-config", "Changed scan settings", None, None),
    ("POST", r"/api/signals/manual", "Added a signal from a link", None, None),
    ("POST", r"/api/signals/[^/]+/verify", "Verified a signal", None, None),
    ("POST", r"/api/signals/[^/]+/opportunity", "Created an opportunity from a signal", None, None),
    ("POST", r"/api/accounts/[^/]+/confidence/validate", "Validated account confidence", None, None),
    ("POST", r"/api/accounts/[^/]+/enrich", "Enriched an account", None, None),
    ("POST", r"/api/accounts/[^/]+/rescore", "Rescored an account", None, None),
    ("POST", r"/api/accounts", "Added an account", None, None),
    ("POST", r"/api/lists", "Created a list", None, None),
    ("POST", r"/api/contacts/[^/]+/verify", "Verified a contact", None, None),
    ("POST", r"/api/contacts", "Added a contact", None, None),
    ("POST", r"/api/outreach/draft", "Drafted outreach", None, None),
    ("POST", r"/api/outreach/[^/]+/approve", "Approved outreach", None, None),
    ("POST", r"/api/outreach/[^/]+/edit", "Edited outreach", None, None),
    ("POST", r"/api/outreach/[^/]+/sent", "Marked outreach as sent", EXTERNAL, "Recorded as sent. Undo removes that record. A message actually sent outside the app is not recalled."),
    ("POST", r"/api/outreach/[^/]+/reply", "Logged a reply", None, None),
    ("POST", r"/api/content/generate", "Generated content", None, None),
    ("POST", r"/api/leads/[^/]+/stage", "Moved a lead stage", None, None),
    ("POST", r"/api/leads/[^/]+/activity", "Logged lead activity", None, None),
    ("POST", r"/api/leads/[^/]+/handover", "Created a handover card", None, None),
    ("POST", r"/api/leads", "Created a lead", None, None),
    ("POST", r"/api/handovers/[^/]+/decide", "Decided a handover", None, None),
    ("POST", r"/api/handovers/[^/]+/approve", "Approved a handover card", None, None),
    ("POST", r"/api/handovers/[^/]+/email", "Emailed a handover card", EXTERNAL, "The email cannot be recalled. The card's status is reverted in the app."),
    ("POST", r"/api/plan/generate", "Generated a plan", None, None),
    ("POST", r"/api/members", "Added a team member", BLOCKED, "Member changes are not undoable here. Remove the member to reverse an addition."),
    ("PATCH", r"/api/members/[^/]+", "Changed a team member", BLOCKED, "Member changes are not undoable here. Change the role back manually."),
    ("POST", r"/api/members/[^/]+/password", "Changed a password", BLOCKED, "Password changes cannot be undone."),
    ("DELETE", r"/api/members/[^/]+", "Removed a team member", BLOCKED, "Removing a member cannot be undone. Invite them again."),
    ("POST", r"/api/retention/run", "Ran automatic deletion", BLOCKED, "Automatic deletion cannot be undone."),
    ("PUT", r"/api/delivery/settings", "Saved delivery settings", None, None),
    ("PUT", r"/api/email/settings", "Saved email sending settings", None, None),
    ("DELETE", r"/api/email/settings", "Removed email sending settings", None, None),
    ("POST", r"/api/email/test", "Sent a test email", EXTERNAL, "The test email was sent and cannot be recalled."),
    ("POST", r"/api/briefs/[^/]+/email-sent", "Recorded a brief as emailed", EXTERNAL, "Recorded as emailed. The email itself cannot be recalled."),
    ("POST", r"/api/briefs/[^/]+/instruction/[^/]+/done", "Ticked off an instruction", None, None),
    ("POST", r"/api/briefs/[^/]+/instruction", "Added an instruction to a brief", None, None),
    ("POST", r"/api/briefs/[^/]+/reassign", "Reassigned a brief to another RM", None, None),
    ("POST", r"/api/briefs/[^/]+/approve", "Approved a brief for allocation", None, None),
    ("POST", r"/api/briefs/[^/]+/release", "Validated and released a brief to an RM", None, None),
    ("POST", r"/api/briefs/[^/]+/return-to-review", "Sent a brief back to review", None, None),
    ("POST", r"/api/briefs/return-to-review-bulk", "Sent briefs back to review", None, None),
    ("POST", r"/api/briefs/[^/]+/respond", "Recorded an RM response", None, None),
    ("POST", r"/api/briefs/[^/]+/withhold", "Withheld a brief", None, None),
    ("POST", r"/api/briefs/[^/]+/check-links", "Checked brief links", None, None),
    ("POST", r"/api/briefs/prepare", "Prepared briefs for review", None, None),
    ("POST", r"/api/briefs/[^/]+/instruction", "Added an instruction to a brief", None, None),
    ("POST", r"/api/allocation", "Allocated briefs to RMs", None, None),
    ("POST", r"/api/dispatches/[^/]+/sent", "Recorded a dispatch as sent", EXTERNAL, "Recorded as sent. The emails themselves cannot be recalled."),
    ("POST", r"/api/dispatches/[^/]+/delivery", "Recorded dispatch delivery", None, None),
    ("POST", r"/api/dispatches", "Created a newsletter dispatch", None, None),
    ("POST", r"/api/newsletters/send", "Sent the newsletter", EXTERNAL, "Newsletter emails cannot be recalled. The briefs go back to their earlier state in the app."),
    ("POST", r"/api/newsletters/share", "Shared the newsletter preview", EXTERNAL, "Links already opened cannot be recalled. The share link is removed."),
    ("POST", r"/api/consent", "Recorded a consent", BLOCKED, "Consent records are kept as evidence and cannot be undone."),
    ("POST", r"/api/me/delete-request", "Requested account deletion", BLOCKED, "Deletion requests cannot be undone here."),
    ("POST", r"/api/me", "Updated your profile", BLOCKED, "Profile changes are not journaled yet. Change them back in your profile."),
    ("POST", r"/api/privacy/.*", "Privacy action", BLOCKED, "Privacy actions (erasure, suppression, requests, backups) cannot be undone."),
    ("POST", r"/api/links/[^/]+/[^/]+/revoke", "Revoked a share link", None, None),
    ("POST", r"/api/undo/[^/]+", "Undid an action", None, None),
]

_COMPILED = [(m, re.compile(p), lab, pol, note) for m, p, lab, pol, note in RULES]


def describe(method, path):
    """Return (label, policy, note) for a write request."""
    for m, rx, lab, pol, note in _COMPILED:
        if m != method:
            continue
        match = rx.fullmatch(path)
        if match:
            label = lab(match) if callable(lab) else lab
            return label, pol, note
    return "Changed %s" % path.replace("/api/", ""), None, None


def permission_for(kinds):
    """The permission needed to undo a batch: reviewers for briefs and handovers, owners for settings."""
    if kinds & {"brief", "handover"}:
        return "approve"
    if "tenant" in kinds:
        return "configure"
    return "write"


def header_value(text):
    return quote(text or "", safe=" ,.:;()'-")
