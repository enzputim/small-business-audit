# Skill: prospect-research

Discovers and qualifies genuine small-business prospects from public sources.

## Purpose
Find small, independently operated businesses with websites where there is a
realistic possibility of identifying meaningful customer-journey improvements.
Never fabricate businesses or contact information.

## When to use
- Running `python -m src.app discover` to find new candidates
- Running `python -m src.app qualify` to assess discovered businesses
- As part of the daily routine (stage: discovery + qualification)

## How it works
1. `discovery.discover()` fetches configured public sources (directories,
   associations, chambers of commerce, search pages) respecting robots.txt and
   rate limits.
2. Candidates are deduplicated by normalised domain and business identity.
3. `qualification.qualify()` checks: website reachable, plausibly small &
   independent, legitimate public contact channel.
4. Rejected businesses are kept with reasons so they are not rediscovered.

## Output
Business records in SQLite (`private/audit.db`) with status `qualified` or
`rejected` + reason. Source and evidence recorded per fact.

## Safety
- No CSV database.
- No guessed email addresses or invented owner names.
- Respects `AUDIT_COUNTRIES`, `AUDIT_CITIES`, `AUDIT_INDUSTRIES`, crawl limits.
