"""Read-only sender guidance from the packaged directory. No household or ledger."""
from __future__ import annotations

from .audit import DEFAULT_PROCESSING_WINDOW_DAYS
from .policy import InputError, normalize, text
from .routes import search


def _details(route):
    lines = [
        f"{route['sender_exact']} · {route['channel']} · {route['directory_id']}",
        route["provider_scope"],
        f"Official source (checked {route['checked_on']})  {route['source_url']}",
    ]
    if route["destination"] != route["source_url"]:
        lines.append(f"Listed {route['channel']}  {route['destination']}")
    lines.append(f"Eligibility  {route['eligibility']}")
    lines.extend(f"  {i}. {step}" for i, step in enumerate(route["required_steps"], 1))
    if route["requires_physical_enclosure"]:
        lines.append("Requires a physical enclosure. Handle this route manually.")
    if route["confirmation_required"]:
        lines.append("Check the receipt for a required confirmation step.")
    if route["processing_window"]:
        lines.append(f"Timing  {route['processing_window']}")
    days = route.get("processing_window_days")
    if days:
        lines.append(f"Local review interval if recorded at submission · {days} days.")
    else:
        lines.append(f"No numeric window. The kit uses a {DEFAULT_PROCESSING_WINDOW_DAYS}-day fallback reminder.")
    return "\n".join(lines)


def render_lookup(query: str, *, channel=None) -> str:
    """Show only public fields, even if someone pasted a private search string."""
    label = normalize(text(query, "Sender", 400))
    if not label:
        raise InputError("Enter a sender name or directory ID.")
    routes = search(query, channel=channel)["routes"]
    if not routes:
        return ("No matching route in the local directory. Check the printed sender and its official "
                "postal advertising instructions independently. Nothing was saved or sent.")

    exact = [r for r in routes if normalize(r["sender_exact"]) == label]
    if exact:
        heading = "Exact sender label. Verify the current source, scope and your authority before acting."
    else:
        heading = ("Possible alias or keyword match only. The sender label differs. "
                   "Do not rename a sender or attach a route based on this result.")
    if not exact and len(routes) > 3:
        names = list(dict.fromkeys(r["sender_exact"] for r in routes))
        body = (f"{len(routes)} routes. Try the exact printed sender or narrow by channel.\n"
                + " · ".join(names[:8]) + (" …" if len(names) > 8 else ""))
    else:
        body = "\n\n".join(_details(r) for r in (exact or routes))
    return f"{heading}\n\n{body}\n\nLocal research only. Nothing was verified, saved or sent."
