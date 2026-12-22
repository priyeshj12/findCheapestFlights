# Find Cheapest Flights

In 2022 I wanted to go to Korea for as little money as possible. Refreshing Google Flights
all day was not the plan, so I wrote a bot that did it for me and pinged me on Discord when a
ticket got cheap enough.

**It worked. I flew Amsterdam to Seoul and back on a €545 fare.**

![My ticket: Amsterdam to Seoul via Doha with Qatar Airways, back direct with KLM, ticket fare EUR 545.00](assets/ticket.png)

<sub>Dates and personal details are blurred. With the taxes and fees on the receipt it adds up to €545.30.</sub>

## What it does

- Checks **every combination** of departure date and trip length in a travel window, for every
  airport and class you care about: economy, premium economy, business and first.
- Picks the **best flight for the money**, not just the cheapest. A bargain with a ten-hour wait and
  no luggage does not win.
- Tells you what you would really get: carrier, flight numbers, times, layovers, aircraft, legroom,
  cabin and checked bags, and who sells it at what price.
- Says **whether it is a good flight**, with a score out of 100 and the reasons behind it.
- Knows what the trip usually costs and where the price is heading.
- Handles trips with several destinations too.
- Stays quiet on Discord until something is new, or really gets cheaper.

```
AMS → ICN, €685, economy
Good deal, 78/100. €23 below the usual €708. Worth monitoring.

AMS → ICN, 15h 05m, 1 stop
  Sun 25 Apr 20:30 (UTC+2) to Mon 26 Apr 18:35 (UTC+9)
  SK 554 Scandinavian Airlines, AMS 20:30 → CPH 21:50 (1h 20m; Airbus A320neo, legroom 74 cm)
  ⤷ 2h 05m in CPH
  SK 987 Scandinavian Airlines, CPH 23:55 → ICN 18:35 (11h 40m; Airbus A350, legroom 79 cm)

Price           €685, plus €60 for a checked bag (estimate) = €745
Luggage         cabin bag included, checked bag not included
Score           price 33/40 · duration 18/20 · stops 6/10 · layovers 10/10 · times 4/5 · baggage 8/15
Price history   usually €640 to €890, falling 14% in 30 days, now lower than on 92% of the last 62 days
```

<sub>A real result from December 2026, shortened: the return flight is left out.</sub>

## How it works

Google Flights has a price calendar behind its date picker. One request to it returns two months of
departure days for one trip length, mostly within half a second, so six weeks of trips in three
classes takes 24 requests, four at a time. Only trips that are cheap enough and new get a closer
look: pick the best outbound flight, then the best return, then ask what sellers really charge. That
last step matters, because one business class ticket listed at €2,894 turned out to cost €3,543.

Every price goes into SQLite, so it knows what it already told me and what is normal for a route.
What Google does not say is shown as unknown instead of guessed.

Plain Python with a single dependency, `requests`. I wrote the first version in 2022 and rebuilt it
later, but the browser headers it sends are still the ones I captured back then.
