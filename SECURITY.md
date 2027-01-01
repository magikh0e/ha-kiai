# Security policy

Kiaʻi guards homes, so please report security holes privately, not in an issue or discussion.

**[Report a vulnerability](https://github.com/magikh0e/ha-kiai/security/advisories/new)** (you
need a GitHub account). Say which version you run, how to reproduce it, and what someone could
do with it. Leave out camera pictures, PINs, addresses and access tokens.

This is a one-person project, so there is no guaranteed response time. Fixes go into the newest
release only.

## What counts

- Disarming, silencing or weakening the alarm without a PIN, once PINs are set
- Using a PIN outside the zones it is limited to
- Seeing snapshots without signing in or having a valid link
- PINs or snapshots leaking into logs, events or diagnostics
- The alarm failing to go off because of something an intruder can do

## Known limits

- A Home Assistant administrator can change or remove anything, PINs included.
- Anyone who can sign in to Home Assistant can control the devices Kiaʻi listens to and
  sounds, such as turning a siren off directly. They can also look at the saved pictures.
- Home Assistant records each PIN as it is typed in its own database, so a copy of the database
  or a backup can contain it. See [PINs in the database](docs/setup.md#pins-in-the-database).
- A thief who has your PIN can disarm in time, and that deletes the pictures taken on the way in.
- Cutting power or internet stops it. See
  [Staying online](docs/setup.md#staying-online).
