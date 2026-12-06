# Provider inquiries (DRAFTS. Nothing has been sent.)

Placeholders in [brackets] are for the owner. Do not add personal details beyond what the owner chooses to give.

## Inquiry 1: Vike (info@vike.io or Telegram support)

Subject: Free plan archive allowance and research access

Hello,

I am an independent student researcher in the United States using the Vike free plan for personal, non-commercial research on public prediction-market data. I make no commercial use, I do not pass files on, and I publish only aggregate results with the credit "(c) Vike (vike.io)", within section 7 of your Terms.

Could you please clarify:
1. The pricing page says "Free plan: 2 days in Parquet files older than 14 days". Is that two distinct days in total for an account, two days per period (which?), a rolling window, or something else? Is the 14 days measured from the file date or from publication?
2. On 6 December 2026 a request for the 2026-11-17 politics file returned HTTP 403, although that file was 19 days old. A 2026-11-16 file had been served. Which rule produced the refusal, and which days, if any, remain available to my key?
3. Are the REST routes /v1/polymarket/events and /v1/polymarket/orderbook open to the free plan for historical dates? I have not used them for history and will not until you confirm that this is intended.
4. Is there a free or reduced academic or student research arrangement, and what is the right way to request it?

I will not retry refused files and will respect all limits.

Thank you,
[owner name]

## Inquiry 2: Polymarket (hello@polymarket.com, plus the Institute contact once known)

Subject: Permission request: read-only public market data for independent student research

Hello,

I am an independent, non-commercial student researcher in the United States. My project tests whether public prediction-market data contain a reproducible advantage, and a negative answer is an accepted result. It is read-only and simulated: no orders, no wallet, no keys, no funded account, no VPN. I would like to confirm what is permitted before collecting anything.

Questions:
1. May I read public market metadata (Gamma events and markets) from the United States for research?
2. May I retrieve historical prices (/prices-history)?
3. May I take scheduled snapshots of public order books (/book) for a few hundred markets in politics, geopolitics, technology and economy, at most a few thousand requests a day, paced well under any limit, run by hand in the foreground?
4. May I use the public market WebSocket for the same purpose?
5. May I store what I record locally for the length of the research, and publish aggregate results only (never the raw data)?
6. Are there published rate limits, or a research access process through the Polymarket Institute? Whom should I contact?

I will not proceed with items 1 to 4 until I have your written answer.

Thank you,
[owner name and contact]

## Inquiry 3 (optional, only after Inquiry 2): rocklabs-io dataset access

Before applying, ask whether per-market or per-category extraction exists, because the hourly files (about 2 to 3 GB) exceed this project's 2 GB session cap. The application asks for a testable hypothesis and a commitment to share findings: decide whether you accept that commitment first.
