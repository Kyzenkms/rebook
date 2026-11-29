# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Meeting organizers need to respond to requests without manually cross-checking time zones, availability, and outgoing invites. Hackathon judges need to be able to run the same workflow and verify the result independently.

## Product Purpose

Move a two-person meeting from email to an updated calendar entry and a matching reply. The browser desk can also take plain-English requests to find shared availability, book a meeting, or move one. Both inputs use the same calendar and verified outbox. An unsuccessful run leaves the calendar unchanged and explains why it stopped.

## Positioning

The work is not complete when an agent suggests a slot. Rebook checks the slot again at write time, recovers from a competing booking, and exposes the actual calendar and email files plus a replayable receipt.

## Operating Context

The browser desk monitors a local sandbox. Operators can chat, import `.eml` files, monitor a watched inbox, or run examples. The test lab uses isolated scenarios, and run history carries real run artifacts.

## Capabilities and Constraints

No public mail transport, local AI models, or required API keys. Custom profiles set calendar data, working hours, identities, and time zones. The optional hosted intent check only reads synthetic sample mail. Calendar changes, conditional offline fallback, cancellation, and verification come from the existing backend. Distinguish synthetic replay data from live wall-clock time.

## Evidence on Hand

The repo contains actual run receipts, recorded demos, official in-track Trap Pack results, and a repeatable scheduling workload. No organizer time-saving or production adoption claims have been measured.

## Product Principles

- Make it easy to see what changed and whether a reply was written.
- Explain rejected candidates and review states without exposing raw internal payloads.
- Make Stop easy to reach during a run and make exported proof usable outside the desk.
