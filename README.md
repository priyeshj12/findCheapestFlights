# Find Cheapest Flights

In 2022 I wanted to go to Korea for as little money as possible. Refreshing Google Flights
all day was not the plan, so I wrote a bot that did it for me and pinged me on Discord when a
ticket got cheap enough.

**It worked. I flew Amsterdam to Seoul and back on a €545 fare.**

![My ticket: Amsterdam to Seoul via Doha with Qatar Airways, back direct with KLM, ticket fare EUR 545.00](assets/ticket.png)

<sub>Dates and personal details are blurred. With the taxes and fees on the receipt it adds up to €545.30.</sub>

## What it does

- Checks **every combination** of departure date and trip length in a travel window, not just the
  dates you happened to think of.
- Sends the cheapest ones to Discord, each with a link that opens that exact trip on Google Flights.
- Stays quiet until something changes: a trip is only mentioned again when its price really drops.

```
259 trips, cheapest €685, 2 worth an alert
€685  2027-04-26 to 2027-05-03, 7 nights
€685  2027-04-29 to 2027-05-03, 4 nights
```

## How it works

Google Flights has a price calendar behind its date picker. One request to it returns up to 200
combinations of departure and return date, so a six-week window with trips of one to seven nights
takes four requests. Prices go into SQLite, get compared with what was already announced, and
whatever is new or clearly cheaper becomes one Discord message.

Plain Python with a single dependency, `requests`. I wrote the first version in 2022 and rebuilt it
later, but the browser headers it sends are still the ones I captured back then.
