# Spikes on X, steps on Reddit: how the news cycle moves long COVID drug talk

<p class="dek">We compared daily mentions of 24 long COVID drugs on X and Reddit over five years. X spikes when a story breaks and falls back within days. Reddit barely moves, and when it does, the change lasts.</p>

<p class="byline">PatientPunk analysis · data to 11 November 2025 · written 20 November 2026</p>

This post measures how much daily talk about 24 long COVID drugs follows the news, on X and on Reddit, over five years.

An example of the difference. On 18 October 2022, Reuters ran a feature on low-dose naltrexone (LDN) for long COVID. X went from 19 posts mentioning LDN and long COVID in the previous week to 51 on that day, twelve of them the same sentence posted by news and radio accounts. Within three weeks it was back to three or four posts a day. On r/covidlonghaulers, daily LDN mentions rose from five or six to nine or ten over the following weeks and stayed there.

We call the first pattern a spike and the second a step.

> **The short version**
>
> - **X is more volatile than Reddit for 18 of 24 drugs.** Much of the difference is one headline shared word for word by many accounts.
> - **News moves X whatever it says.** Two null Paxlovid trials lifted X as much as a positive one. On Reddit, the weeks after rose for good news and fell for bad.
> - **Spikes rarely become steps.** Two months after an X spike, Reddit is 3% busier than after a random date.
> - **Spike-day posts are less often from patients.** About 40% fewer become treatment reports, and the people a spike brings in mostly don't return.
> - **Our X corpus caught the headlines and missed the patients.** Every X query required a long COVID term. Headlines say it; patients discussing their dose usually don't.

## Why it matters

PatientPunk reads patient posts to learn which treatments people try and how they work out. That only works if the volume of talk about a drug says something about patients. If it mostly tracks the news, raw volume stops meaning use, every trend follows the news calendar, and posts written during a spike come from a different crowd.

We tested whether X is more news-driven than Reddit, across 24 drugs, over the same 1,929 days on both platforms.

## Data

We used three sources. X's own complete daily count of posts naming LDN alongside long COVID: 5,150 posts, no gaps. A scraped X corpus for 88 drug keywords: 87,041 posts from 32,515 accounts, each of which had to name a drug *and* a long COVID term. And all of r/covidlonghaulers, 1.85 million posts and comments, where a post only had to name the drug, because the whole subreddit is about long COVID.

### We caught the headlines and missed the patients

That difference matters. Headlines say "long COVID". A patient describing a dose change or a crash usually doesn't. When we later pulled every LDN post from 70 X accounts we knew discussed it, **79% were missing from our corpus**, almost all for lack of a long COVID term. In a separate screen of 799 X patients, 60 of the 152 who posted about LDN had no post in our corpus at all. And what we caught was less often patients: a third of the X posts we labelled described someone's actual use of LDN, against two thirds on Reddit.

So the X series here is the long-COVID-framed conversation, the part the news reaches. It can answer whether the news drives X. It cannot say what patients on X say, and we don't use it for that. The sampling difference doesn't explain what follows: holding Reddit to the same rule widens X's lead.

Throughout, we count **distinct accounts per day**, not posts. Counting posts lets one busy thread or one bot look like a surge: on one day in August 2024, 275 aspirin posts came from two accounts.

## One drug, five years

![LDN daily volume on X and on Reddit, 2020–2025](figures/fig1_ldn_timeline.svg)

<p class="caption"><b>Figure 1.</b> Daily LDN discussion. Top: every X post naming LDN and long COVID, from X's complete count. Bottom: distinct people mentioning LDN on r/covidlonghaulers each day. The black line is the median of the surrounding 28 days.</p>

On Reddit, LDN discussion grows from almost nothing in 2021 to 15–20 people a day in 2025, wobbling gently around a rising level. On X, after reaching three posts a day in 2022, there is no trend: three or four a day, broken by single days of 20 to 50.

To see what those single days were, we compared the words in spike-day posts with the words in all LDN posts. The biggest spike, May 2024, was "ABC", "Griffith", "university", "trial": the Australian broadcaster's report on a naltrexone trial at Griffith University. The second was Reuters. A third, May 2025, was "calcium", "TRPM", "ion channel": Griffith's laboratory work. Each spike is a story.

On those same days, Reddit never reached its own top 15%, and three times it was *below* normal. Reddit didn't spike. It changed level, which a spike detector can't see.

In the week Reuters published, X ran at 8.3× its usual volume; by week three, 1.4×. Reddit was at 2.1× in week one, peaked in week *two*, and was still at 2.0× in week three. The rest of the subreddit was only 11–16% busier, so this was LDN, not a busy month. And it held: five or six people a day before the story, nine or ten after, and it never returned.

The extra people were mostly patients already in the subreddit who had never mentioned LDN. First-time LDN mentions went from about 13 a week to 32. Regulars rose far less. The story didn't bring new people to the community; it turned the community's attention to a drug.

## Nine dated releases

Spikes found by searching for spikes can only show news that worked. So we took nine releases by publication date, whatever followed: trial results, agency announcements and press features about LDN, Paxlovid and ivermectin.

![First-week lift for nine dated releases on X and Reddit](figures/fig_dated_events.svg)

<p class="caption"><b>Figure 2.</b> Account-days mentioning the drug in the seven days from the release, as a multiple of the four weeks before. Log scale. Hollow points are ivermectin releases about acute COVID, which our long-COVID-only queries mostly can't see.</p>

Every LDN and Paxlovid release lifted X three to ten times in its first week, each among the top 6% of all weeks. The same weeks on Reddit came in at 1.1 to 1.4 times normal: ordinary weeks. Reuters was the one exception.

Two of the Paxlovid releases were null results: trials finding Paxlovid did nothing for long COVID. X jumped for them (9.1× and 4.3×) as hard as for the positive VA study (8.6×). Reddit's following weeks diverged: above normal after the positive study and the RECOVER trial launch, below normal after the two null results. X reacts to whether something is news. The patient community reacts to what the news says.

## Across 24 drugs

![Volatility of attention for 24 drugs on X and Reddit](figures/fig3_cross_drug.svg)

<p class="caption"><b>Figure 3.</b> Day-to-day volatility of attention (√α) on Reddit and X, with 95% intervals. √α = 0.3 means interest on a typical day sits about 30% above or below its monthly level. Points above the line are more volatile on X.</p>

LDN might have been special, so we ran the same measure on every drug with enough posts on both platforms. √α is how far interest swings from day to day around its monthly level, after removing the noise you'd expect from small counts. It ignores slow growth and lasting steps. It measures spikiness and nothing else.

For **18 of 24 drugs**, attention is more volatile on X. The typical drug swings 67% from day to day on X and 47% on Reddit.

Three things stand out. Both platforms agree on which drugs are news drugs: metformin, hyperbaric oxygen, Paxlovid and interferon are volatile everywhere, because the press covered their trials. Everyday staples barely move anywhere: zinc, quercetin, antihistamines and famotidine are taken and discussed steadily. And politicised drugs are the exception. Hydroxychloroquine, ivermectin and IVIG are as volatile on Reddit as on X. When a drug becomes a story in its own right, the news reaches the patient community too.

One qualification. Much of X's extra volatility is one headline shared word for word by many accounts, usually through a site's share button. On spike days these headline relays are 19% of X posts, against 7% on ordinary days. On one day, 78 accounts posted the same hyperbaric oxygen headline on a single day. Count each headline once, however many accounts shared it, and X is still more volatile for 16 of 24 drugs, but the gap narrows to a ratio of 1.3 and its interval includes 1.

We don't think that is the fair test: a headline shared by 78 accounts is the news reaching 78 people, even if each just pressed a button. But it shows what an X spike is made of. It is one sentence shared by 78 accounts, not 78 people writing about the news.

It isn't bots. We flagged posts from vendors, from accounts repeating the same text, and from coordinated groups: 4.7% of X posts. They post *less* on spike days, and removing them leaves 220 of 225 spikes standing. They matter for treatment reports instead, below.

## Do spikes become steps?

Reuters was the one case where an X spike came with a lasting step on Reddit. How unusual is that? For each of 219 X spikes, we compared Reddit's level for that drug in the eight weeks after with the eight weeks before, then did the same for random dates.

Reddit after an X spike is **3% busier** than after a random date, with an interval from −3% to +9%. Reddit notices the stories that light up X, reaching 1.3× on the day, and is back to normal within a week. The few steps that did follow X spikes came with changes in access or evidence, not commentary: Paxlovid just after US authorisation, metformin the winter its trial results landed. One story can move the patient community. Most of what makes X spike never reaches it.

## Who posts during a spike

![Composition of X posts on spike days versus nearby normal days](figures/fig6_composition.svg)

<p class="caption"><b>Figure 4.</b> Share of X posts with each property on spike days (blue) and on ordinary days within four weeks of a spike (grey), with 95% intervals that resample whole days.</p>

Spikes don't just mean more patients talking. On LDN spike days, 17% of X posts become treatment reports, against 28% on ordinary days nearby. The share describing the poster's own use almost halves, from 36% to 20%. Ivermectin shows the same drop, and neither comes from bots. The news doesn't change what patients say on X; it buries it.

The people a spike brings in don't stay. On X, someone whose first post about a drug falls on a spike day posts about it again 11.5% of the time, against 14.9% for someone who arrives on an ordinary day, for 20 of the 24 drugs. On Reddit, where a spike is usually one popular thread, the gap is barely there.

Bots matter here. Vendor scripts are written as testimonials: "I was vaccine injured and my colleague referred me to …, who helped me out with ivermectin." PatientPunk's pipeline reads them as patients reporting their own use. **141 of the 2,186 ivermectin treatment reports on X come from flagged posts, and every one is positive.** For ivermectin that hardly moves the positive share, because the genuine reports are overwhelmingly positive too. For a drug with mixed reviews, the same campaign would move it a lot. Few people saw these posts; they got 1.2% of the likes. They distort what a scraper counts more than what anyone on X reads.

## What this can't tell you

- **Platform or population?** We measured the gap between a patient support group and a public square. We can't separate the platform's design from who is in the room.
- **Observational, not causal.** News events come from their footprint in word counts and a hand-picked list of nine releases. Reddit's LDN discussion was already rising when Reuters published.
- **The X sample is the headline-framed conversation.** Pulling every post from each author would add everyday patient talk and probably lower X's measured volatility, though the matched-keyword check suggests it wouldn't close the gap.
- **Small series are noisy.** The conclusion rests on the paired test over all 24 drugs, not on any one.

## So: patients or the news?

The three concerns from the start:

**Raw volume says little about use.** On X, yes. The number of people discussing LDN on Reddit each day nearly tripled from 2022 to 2025. On X it stayed at three or four posts a day outside spikes. X gets the long-run direction right for 22 of 24 drugs, but exaggerates drugs in the news and understates the staples: in 2025, antihistamines were 14% of drug talk on Reddit and 2.5% on X.

**Trends track the news calendar.** On X, yes, for 18 of 24 drugs, and null trials move it as much as positive ones. On Reddit, rarely. When news does reach the patient community, it shows up as a step that spike detection misses, made mostly of people already there turning to the drug for the first time.

**Spike posts come from a different crowd.** Yes. About 40% fewer become treatment reports, half as many describe the poster's own use, and the newcomers mostly don't return.

In short: X spikes with the news and fades. When news does reach patients, which is rare, it shows up on Reddit as a smaller, slower step that can last.

So we read X for direction and Reddit for the patient record. We count accounts rather than posts, strip vendor scripts before quoting sentiment, and compute any X-based estimate with and without its spike windows. On Reddit we look for steps, and ask who made them.

---

## Appendix

### A1. What we would do differently

The X corpus was a keyword sample that needed every post to name the condition, kept only the first 280 characters, and knew nothing about the author. Next time:

1. **Store and search the full post**, and keep conversation ids so replies can be read in context.
2. **Search by author, not just by keyword.** Find authors who name the drug and the condition once, then pull all their posts about the drug: 4.8× as many posts for the 70 authors we checked.
3. **Pull author profiles** and flag bios that name long COVID, ME/CFS or POTS. The account creation date is also a bot signal.
4. **Widen the term lists** with brand names, abbreviations, misspellings and non-English forms, and add one query without the condition term so news about acute COVID isn't lost.
5. **Pair every scrape with a complete count**, run with the same terms at the same time, and match the query rules across platforms.
6. **Fix the rules first.** Write down which releases qualify before looking, have a person check a sample of every model's labels, and save the script behind every number.

### A2. The Reuters weeks

<!-- table:reuters_weeks -->
| Series | Weekly baseline | Week 1 | Week 2 | Week 3 |
|---|---:|---:|---:|---:|
| <span class="tw">X full count</span>, posts | 19.0 | 158 (**8.3×**) | 59 (3.1×) | 27 (1.4×) |
| <span class="tw">X scraped corpus</span>, account-days | 15.0 | 144 (**9.6×**) | 54 (3.6×) | 28 (1.9×) |
| <span class="tw">X</span>, posts that became treatment reports | 4.0 | 13 (**3.2×**) | 13 (3.2×) | 9 (2.2×) |
| <span class="rd">Reddit</span>, account-days mentioning LDN | 40.8 | 86 (**2.1×**) | 94 (2.3×) | 80 (2.0×) |
| <span class="rd">Reddit</span>, LDN treatment reports | 25.5 | 56 (**2.2×**) | 63 (2.5×) | 37 (1.5×) |
| <span class="rd">Reddit</span>, <em>all</em> subreddit activity | 8,736.8 | 9,757 (**1.1×**) | 10,135 (1.2×) | 9,671 (1.1×) |
<!-- /table -->

<p class="caption">Each week is compared with the average of the four weeks before. Week 1 starts on publication day, 18 Oct 2022. Treatment reports are posts from which PatientPunk's pipeline extracted an LDN report.</p>

![Two LDN news events in detail](figures/fig2_ldn_events.svg)

<p class="caption"><b>Figure A1.</b> The two biggest LDN events, each as a multiple of the platform's average in the four weeks before (days −35 to −8). After Reuters (left), X falls back within days while Reddit stays above its old level for the following month. After the Griffith coverage (right), X drops below its old level after the first week.</p>

![First-time and returning LDN posters on Reddit around the Reuters story](figures/fig_reuters_newcomers.svg)

<p class="caption"><b>Figure A2.</b> Distinct people mentioning LDN on r/covidlonghaulers each week, split into first-time and returning posters. Week 1 starts on 18 October 2022. Of the 96 people whose first LDN mention came in the three Reuters weeks, 31% had joined the subreddit within the previous month, against a median of 41% for comparable three-week groups. Only 15 of the 96 first reported LDN use on a later day, about the same as other groups, so the data can't show that the story led anyone to start the drug.</p>

### A3. LDN spikes on X and what caused them

<!-- table:events -->
| Spike (UTC) | X posts that day (baseline) | X, 3 days vs baseline | Reddit account-days, same 3 days | Distinctive words in the X posts |
|---|---|---|---|---|
| 2024-05-07 | 50 (3.0) | **10.3×** (99th pct) | 0.87× (32nd pct) | abc, university, griffith, researchers, trial, patients |
| 2022-10-18 | 51 (4.5) | **7.0×** (97th pct) | 1.32× (75th pct) | lifting, promise, addiction, shows, fog, drug |
| 2023-05-18 | 34 (3.0) | **6.3×** (97th pct) | 1.17× (63rd pct) | few, use, brain, low-dose, used, pain |
| 2023-03-22 | 27 (4.0) | **4.8×** (95th pct) | 1.27× (71st pct) | treat, longcovid |
| 2023-10-31 | 19 (3.0) | **3.8×** (94th pct) | 1.48× (83rd pct) | used, brain |
| 2022-07-05 | 19 (3.0) | **3.1×** (92nd pct) | 1.17× (62nd pct) | clotting, off, treatment, used, pain, longcovid |
| 2024-07-27 | 23 (6.5) | **2.8×** (90th pct) | 0.97× (42nd pct) | *none: no scraped posts that day* |
| 2025-05-16 | 21 (5.0) | **2.5×** (88th pct) | 0.98× (42nd pct) | calcium, trpm, ion, channel, function, low-dose |
<!-- /table -->

<p class="caption">The eight biggest spikes in X's complete LDN count. "3 days vs baseline" adds up the spike day and the next two days and divides by their baselines; the percentile ranks that ratio against all roughly 1,900 three-day windows in the same series. Words come from the scraped posts and had to appear in at least 15% of that window's posts. Sources: the <a href="https://www.yahoo.com/news/addiction-drug-shows-promise-lifting-101204918.html">Reuters feature</a> and the <a href="https://www.abc.net.au/news/2024-05-07/qld-griffith-university-trial-naltrexone-long-covid/103800050">ABC report</a>.</p>

### A4. Nine dated releases

<!-- table:dated -->
| Release | Drug | Date | X account-days, week 1 | Reddit account-days, week 1 | X, weeks 2–4 | Reddit, weeks 2–4 |
|---|---|---|---:|---:|---:|---:|
| FDA social post | Ivermectin | 2021-08-21 | **1.1×** (67th pct) | 1.6× (85th pct) | 0.9× | 1.1× |
| TOGETHER results | Ivermectin | 2022-03-30 | **0.9×** (40th pct) | 1.0× (50th pct) | 0.8× | 1.4× |
| Reuters feature | LDN | 2022-10-18 | **9.6×** (99th pct) | 2.1× (94th pct) | 2.4× | 2.0× |
| ACTIV-6 results | Ivermectin | 2022-10-21 | **1.3×** (77th pct) | 1.2× (64th pct) | 0.9× | 0.6× |
| VA prevention study | Paxlovid | 2022-11-06 | **8.6×** (99th pct) | 1.3× (76th pct) | 1.8× | 1.5× |
| NIH RECOVER launch | Paxlovid | 2023-07-31 | **3.2×** (95th pct) | 1.2× (67th pct) | 2.0× | 1.7× |
| Griffith trial (ABC) | LDN | 2024-05-06 | **4.3×** (98th pct) | 1.1× (67th pct) | 0.9× | 1.2× |
| STOP-PASC results | Paxlovid | 2024-06-07 | **9.1×** (99th pct) | 1.4× (79th pct) | 1.4× | 0.8× |
| PAX LC results | Paxlovid | 2025-04-03 | **4.3×** (97th pct) | 1.4× (80th pct) | 1.4× | 0.7× |
<!-- /table -->

<p class="caption">The percentile ranks each week-1 lift against every seven-day window of the same series. "Weeks 2–4" is the average of the following three weeks against the same baseline. Sources: <a href="https://www.fda.gov/media/160265/download">FDA</a>, <a href="https://www.nejm.org/doi/full/10.1056/NEJMoa2115869">TOGETHER</a>, <a href="https://www.yahoo.com/news/addiction-drug-shows-promise-lifting-101204918.html">Reuters</a>, <a href="https://jamanetwork.com/journals/jama/fullarticle/2797483">ACTIV-6</a>, <a href="https://news.va.gov/press-room/paxlovid-reduces-risk-of-long-covid/">VA</a>, <a href="https://recovercovid.org/news/nih-launches-long-covid-clinical-trials-through-recover-initiative-opening-enrollment">NIH RECOVER</a>, <a href="https://www.abc.net.au/news/2024-05-07/qld-griffith-university-trial-naltrexone-long-covid/103800050">ABC</a>, <a href="https://pmc.ncbi.nlm.nih.gov/articles/11161857/">STOP-PASC</a>, <a href="https://medicine.yale.edu/news-article/does-paxlovid-reduce-long-covid-symptoms-yale-led-trial-finds-out/">PAX LC</a>.</p>

### A5. What fills the busiest X weeks

<!-- table:peaks -->
| Drug | Week starting | Posts | Accounts | Most from one account | What was circulating |
|---|---|---:|---:|---:|---|
| LDN | 2022-10-17 | 160 | 135 | 12 | 19 contain “Reuters” or its headline |
| LDN | 2024-05-06 | 96 | 75 | 5 | 29 contain “Griffith” |
| Ivermectin | 2024-05-06 | 409 | 315 | 32 | 192 contain “Cuomo” |
| Ivermectin | 2021-05-31 | 189 | 70 | 107 | 107 contain the opening “another study on ivermectin” |
| Paxlovid | 2022-11-07 | 1,138 | 925 | 12 | 120 contain “VA study”; 391 contain “risk of long COVID” |
| Paxlovid | 2022-04-18 | 610 | 496 | 7 | 149 contain the Reuters headline “the case for testing” |
<!-- /table -->

<p class="caption">The two busiest X weeks for each of three drugs, with the phrases that recur in them. Weeks start on Monday (UTC). Five of the six peaks trace to a dated story; the sixth is one account posting the same claim 107 times.</p>

### A6. How we measured news-driven attention

We treat each day's count as Poisson noise around an underlying level of interest, the month's average multiplied by a daily shock: λ_t = m_month · (1 + ε_t). The overdispersion **α = Var(ε)** measures how much interest moves from day to day once the monthly level and counting noise are removed. We estimate it by the method of moments, pooled over months:

<pre><code>α̂ = Σ_t [ (y_t − ȳ_m)² · n_m/(n_m − 1) − ȳ_m ]  /  Σ_t ȳ_m²</code></pre>

Here y_t is the day's count, ȳ_m the average for its calendar month and n_m the number of days in the month. √α works like a coefficient of variation. Because each month's average is removed, slow growth and lasting steps don't count as volatility. Because expected counting noise is removed, quiet series aren't penalised: thinning each Reddit series to X's volume changed α by a median of 0.003. Confidence intervals come from 1,000 bootstrap samples of whole calendar months.

A day is a **spike** if its count is at least 3× its local baseline (the median of the 28 surrounding days, excluding the day itself) and a count that high would happen by chance less than once in 1,000 times. **Spike share** is the extra volume on spike days as a fraction of all volume.

| LDN | <span class="tw">X (full count)</span> | <span class="rd">Reddit (people/day)</span> |
|---|---:|---:|
| Volatility √α, daily | **0.79** | 0.30 |
| Volatility √α, weekly totals within quarters | 0.63 | 0.18 |
| Spike share | **13.1%** | 0.7% |
| Share of volume on the busiest 1% of days | 9.5% | 4.0% |

### A7. All 24 drugs

<!-- table:drugs -->
| Drug | X account-days | Reddit account-days | X volatility √α (95% CI) | Reddit volatility √α (95% CI) | X spike share | Reddit spike share |
|---|---:|---:|---|---|---:|---:|
| Metformin | 6,225 | 2,636 | 1.33 (0.69–1.64) | 0.75 (0.68–0.83) | 24.8% | 12.5% |
| HBOT | 2,568 | 3,081 | 1.32 (0.54–1.77) | 0.64 (0.51–0.78) | 12.2% | 7.9% |
| Interferon | 783 | 383 | 1.23 (0.78–1.40) | 1.12 (0.67–1.54) | 18.6% | 16.6% |
| Paxlovid | 18,404 | 7,842 | 0.91 (0.56–1.09) | 0.54 (0.49–0.60) | 13.8% | 7.8% |
| Hydroxychloroquine | 1,503 | 838 | 0.90 (0.45–1.12) | 1.09 (0.84–1.29) | 10.7% | 16.6% |
| Maraviroc | 1,153 | 2,388 | 0.87 (0.65–1.07) | 0.58 (0.49–0.66) | 12.2% | 5.6% |
| Fluvoxamine | 1,115 | 2,108 | 0.87 (0.47–1.20) | 0.37 (0.27–0.48) | 12.7% | 3.4% |
| LDN | 3,741 | 17,119 | 0.85 (0.52–1.10) | 0.30 (0.27–0.33) | 11.1% | 0.7% |
| IVIG | 1,291 | 2,868 | 0.79 (0.67–0.89) | 0.72 (0.61–0.83) | 9.1% | 11.8% |
| Statins | 1,228 | 2,841 | 0.77 (0.57–0.97) | 0.54 (0.46–0.62) | 8.2% | 5.3% |
| Omega-3 | 419 | 3,417 | 0.69 (0.23–1.00) | 0.37 (0.28–0.45) | 8.0% | 2.9% |
| Lumbrokinase | 339 | 1,446 | 0.69 (0.22–1.09) | 0.53 (0.42–0.63) | 12.9% | 4.2% |
| Ivermectin | 10,963 | 4,457 | 0.66 (0.34–0.97) | 0.67 (0.55–0.82) | 6.7% | 10.2% |
| Vitamin D | 3,982 | 10,574 | 0.62 (0.26–0.83) | 0.38 (0.33–0.43) | 5.4% | 3.6% |
| CoQ10 | 554 | 3,468 | 0.60 (0.30–0.84) | 0.49 (0.43–0.54) | 9.9% | 4.0% |
| Vitamin C | 1,358 | 4,649 | 0.59 (0.37–0.78) | 0.26 (0.20–0.31) | 4.7% | 1.1% |
| Melatonin | 1,872 | 6,346 | 0.56 (0.31–0.78) | 0.51 (0.45–0.57) | 5.0% | 5.8% |
| H1 antihistamines | 1,815 | 23,055 | 0.44 (0.23–0.60) | 0.29 (0.26–0.32) | 3.5% | 0.6% |
| Famotidine | 877 | 8,249 | 0.43 (0.26–0.59) | 0.34 (0.30–0.38) | 4.8% | 1.9% |
| Nattokinase | 2,464 | 5,635 | 0.39 (0.30–0.49) | 0.35 (0.30–0.41) | 4.6% | 3.4% |
| Aspirin | 1,918 | 6,616 | 0.37 (0.26–0.46) | 0.45 (0.40–0.49) | 3.1% | 4.3% |
| Quercetin | 1,261 | 4,577 | 0.33 (0.19–0.46) | 0.38 (0.31–0.45) | 2.6% | 2.4% |
| Serrapeptase | 657 | 1,624 | 0.30 (0.00–0.51) | 0.40 (0.32–0.49) | 4.8% | 2.7% |
| Zinc | 2,473 | 5,146 | 0.16 (0.00–0.30) | 0.37 (0.29–0.45) | 1.0% | 3.1% |
<!-- /table -->

The median α ratio between X and Reddit is 1.62 (95% bootstrap CI 1.20–2.62; Wilcoxon signed-rank p = 0.0065), which is 1.27 on the √α scale. Both platforms agree on which drugs are news drugs (Spearman ρ = 0.61, p = 0.002). On Reddit, the most-discussed drugs are the most stable (ρ = −0.63 between volume and α, p = 0.001).

![Share of attention that is spike surplus, by drug](figures/fig4_spike_share.svg)

<p class="caption"><b>Figure A3.</b> Spike share by drug. It is higher on X for 18 of 24 drugs, by a median factor of 1.65 (95% CI 1.12–2.47). For the typical drug, 8.1% of X attention is surge surplus, against 4.1% on Reddit. Thinning each Reddit series to X's volume, since quiet series produce spikes by chance, still leaves X higher for 19 of 24 (median factor 1.50).</p>

### A8. Event-locked responses

![Event-locked average response on both platforms](figures/fig5_epoch.svg)

<p class="caption"><b>Figure A4.</b> Average daily activity around spikes, as a multiple of each platform's level in days −35 to −8, with 95% bootstrap bands over events. Left: 222 X spikes with at least 4 extra people, the biggest in any 14-day stretch. Right: 370 Reddit spikes. The platform used to pick the events always peaks on day 0 by construction; the figure shows how the other platform responds. Around X spikes, Reddit reaches 1.30× on the same day (95% CI 1.18–1.45) and averages 1.03× over days 7–14. Around Reddit spikes, X was already at 1.14× the week before, which suggests stories building outside both platforms. The daily correlation between the two LDN series is at most 0.06 at any lag from −5 to +5 days.</p>

The step test uses the 219 X spikes with eight weeks of data on each side, measuring Reddit as people per subreddit post so the subreddit's own growth cancels out. Reddit's level after an X spike is 3% higher than after random dates (95% CI −3% to +9%), and 4% higher than after comparison dates within 90 days (−3% to +12%). A clear step, a rise of at least 1.3× with p < 0.01, follows 18% of X spikes and 14% of random dates. Reuters is 1.33× on this measure.

### A9. Composition of spike-day posts

| | LDN spike | LDN nearby | Difference (95% CI) | Ivermectin spike | Ivermectin nearby | Difference (95% CI) |
|---|---:|---:|---|---:|---:|---|
| Becomes a treatment report | **16.6%** | 28.1% | −11.5 pts (−15.4 to −6.8) | **13.7%** | 21.9% | −8.2 pts (−12.4 to −3.4) |
| Describes the poster's own use | **19.5%** | 35.7% | −16.2 pts (−22.0 to −9.2) | — | — | |
| First post by this person about the drug | 52.0% | 45.9% | +6.2 pts (−2.3 to +14.2) | **69.1%** | 54.9% | +14.3 pts (+6.9 to +21.0) |
| Positive, among reports | 70.3% | 77.8% | −7.5 pts (−16.3 to +0.5) | 93.7% | 91.9% | +1.8 pts (−2.7 to +5.8) |
| Posts | 667 | 2,580 | | 1,037 | 4,423 | |

Intervals resample whole days (2,000 times), since posts from the same day share a story. "Describes own use" comes from a separate personal-use classifier that labelled 2,273 LDN posts; ivermectin was not labelled. Without flagged bot and marketer posts, report yield is 17.4% against 28.3% for LDN and 11.4% against 22.0% for ivermectin.

Returns: a return is another post about the same drug between one week and six months after the first, using only first posts made at least six months before the end of the data. On X, spike-day newcomers return 11.5% of the time against 14.9% (Mantel–Haenszel odds ratio 0.64, 95% CI 0.58–0.70). On Reddit, 26.0% against 29.4% (odds ratio 0.90, 0.82–0.99).

### A10. Bots, marketers and copy-paste

We stripped every post to its bare text and grouped posts sharing at least 60% of their four-word phrases. A group of three or more is a repeat. Each post gets one role, in order: **vendor** (a sales cue such as a referral script, a WhatsApp number, a discount code, "#ad" or a known online pharmacy), **flood** (one account, the same text three or more times), **coordinated** (several accounts, at most one per three copies), **headline relay** (at least three accounts, more than one per three copies, a link in most copies), or **organic**. The first three together are "bots and marketers": 3,934 of 84,420 X posts (4.7%) from 366 accounts, and 1.0% of drug posts on Reddit.

<!-- table:bots_validation -->
| Role | Posts on X | Labelled | Read as | Share (95% CI) | Handle ends in 6+ digits | Account under 90 days old |
|---|---:|---:|---|---:|---:|---:|
| Vendor | 541 | 28 | selling something | 28/28 (88–100%) | 0.7% | 12.0% |
| Flood | 3,366 | 30 | marketing or repetitive campaigning | 28/30 (79–98%) | 13.1% | 3.6% |
| Coordinated | 27 | 15 | marketing or repetitive campaigning | 11/15 (48–89%) | 0.0% | 3.7% |
| Headline relay | 5,148 | 30 | a news or paper share | 29/30 (83–99%) | 3.9% | 3.4% |
| Organic | 74,966 | 102 | marketing or repetitive campaigning we missed | 6/102 (3–12%) | 4.9% | 3.6% |
<!-- /table -->

<p class="caption">220 posts sampled at random within each role and labelled by reading. Intervals are Wilson 95% intervals. Account age is decoded from the X user id. The 6 of 102 organic posts that turned out to be marketing or campaigning suggest 2,000–9,200 more such posts on X, up to three times what the rules flag.</p>

![What X posts are made of on spike days and ordinary days](figures/fig7_bots.svg)

<p class="caption"><b>Figure A5.</b> Posts naming one of the 24 drugs, by role, on the 225 X spike days and on ordinary days within four weeks of a spike. Bots and marketers are 2.6% of spike-day posts against 4.7% on ordinary days (−2.1 points, 95% CI −3.8 to −0.2). Headline relays are 18.8% against 6.6% (+12.3 points, 95% CI +6.2 to +18.7).</p>

<!-- table:bots -->
| Drug | X posts | Bots and marketers, X | Headline relays, X | Bots and marketers, Reddit | X √α as measured | X √α, bots removed | X √α, relays collapsed | Reddit √α |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Hydroxychloroquine | 1,698 | 9.9% | 12.5% | 0.1% | 0.90 | 0.92 | 0.52 | 1.09 |
| Aspirin | 2,521 | 21.4% | 0.5% | 1.0% | 0.37 | 0.36 | 0.37 | 0.45 |
| Vitamin C | 1,446 | 7.4% | 11.7% | 2.5% | 0.59 | 0.63 | 0.30 | 0.26 |
| Vitamin D | 4,498 | 8.5% | 5.5% | 1.5% | 0.62 | 0.66 | 0.42 | 0.38 |
| HBOT | 2,810 | 5.2% | 7.8% | 0.6% | 1.32 | 1.36 | 0.60 | 0.64 |
| Ivermectin | 12,488 | 8.7% | 3.5% | 1.0% | 0.66 | 0.67 | 0.57 | 0.67 |
| Paxlovid | 20,597 | 3.2% | 8.4% | 0.7% | 0.91 | 0.91 | 0.67 | 0.54 |
| Metformin | 7,012 | 3.3% | 5.7% | 1.2% | 1.33 | 1.33 | 1.33 | 0.75 |
| Melatonin | 2,111 | 6.1% | 2.1% | 3.3% | 0.56 | 0.59 | 0.47 | 0.51 |
| Quercetin | 1,355 | 6.8% | 0.9% | 1.3% | 0.33 | 0.35 | 0.33 | 0.38 |
| Lumbrokinase | 372 | 6.7% | 0.0% | 6.7% | 0.69 | 0.74 | 0.69 | 0.53 |
| Interferon | 895 | 2.6% | 3.9% | 1.4% | 1.23 | 1.25 | 1.20 | 1.12 |
<!-- /table -->

<p class="caption">The twelve drugs with the most bot, marketer and relay posts on X. "Relays collapsed" keeps only the first post of each headline relay. With flagged posts removed, X is more volatile for 18 of 24 drugs (median α ratio 1.64, 95% CI 1.22–2.82) under all 18 clustering rules tried. With relays collapsed, 200 of 225 spikes survive, X is more volatile for 16 of 24, and the median α ratio is 1.28 (95% CI 0.89–1.58); other rules give 1.23–1.52. Relay posts earn 7.0% of likes from 6.1% of posts. Bots and marketers earn 1.2% of likes from 4.7% of posts.</p>

Of the 141 flagged ivermectin reports, 105 are vendor posts and 36 are floods. Removing them lowers ivermectin's positive share from 91.9% to 91.3%. None of the 1,086 LDN reports on X come from flagged posts.

### A11. Robustness

<!-- table:robust -->
| Series | Units | √α | Spike share | Busiest 1% of days hold |
|---|---:|---:|---:|---:|
| X archive count, LDN + long COVID terms (primary) | 5,131 | 0.79 | 13.1% | 9.5% |
| X archive count, expanded LDN synonyms | 5,255 | 0.79 | 12.7% | 9.5% |
| X archive count, adds ME/CFS and long-hauler terms | 7,369 | 0.68 | 11.7% | 7.8% |
| X scraped corpus, posts | 4,067 | 0.93 | 13.9% | 10.9% |
| X scraped corpus, distinct people per day | 3,741 | 0.85 | 11.1% | 9.7% |
| X scraped corpus, distinct texts per day | 4,026 | 0.88 | 13.2% | 10.6% |
| Reddit, posts and comments | 20,926 | 0.39 | 2.0% | 4.2% |
| Reddit, distinct people per day (primary) | 17,119 | 0.30 | 0.7% | 4.0% |
| Reddit, people per day, adjusted for total subreddit activity | 17,119 | 0.28 | 0.7% | 4.0% |
| Reddit, distinct threads per day | 12,202 | 0.09 | 0.1% | 3.2% |
<!-- /table -->

- **Query.** Three X queries (the original terms, extra LDN synonyms, and a wider version adding ME/CFS and long-hauler terms) give √α between 0.68 and 0.79, all above every Reddit version (0.39 at most).
- **Unit.** Counting posts instead of people makes both platforms more volatile. Counting Reddit threads makes Reddit calmer still; X posts against Reddit threads is more volatile on X for 24 of 24 drugs. People per day is the choice least favourable to our conclusion.
- **Infection waves.** Scaling each day's expected Reddit count to that day's total subreddit activity barely changes Reddit's α (√α 0.30 to 0.28 for LDN); the cross-drug result becomes 19 of 24 (median α ratio 1.68).
- **Volume.** Thinning every Reddit series to X's volume changed α by a median of 0.003 and left the result at 18 of 24 (α ratio 1.72, 95% CI 1.24–2.68). Within X, volatility is unrelated to volume (ρ = 0.14).
- **Matched keywords.** Requiring a long COVID term in Reddit posts too widens the gap: 19 of 24, median α ratio 3.07 (95% CI 2.36–4.11). That filter leaves Reddit only 24,014 posts, so the unfiltered comparison is the main result.
- **Day of week.** On weekly totals within quarters, LDN √α is 0.63 on X and 0.18 on Reddit.

### A12. Reproducing this post

Everything runs locally from the files in `twitter_data/`, with no API calls and no paid models.

```bash
uv run python twitter_data_news_blog/analysis/extract.py      # ~2 min: daily counts per drug, both platforms
uv run python twitter_data_news_blog/analysis/analyze.py      # ~10 min: estimators, tests, figures, results.json
uv run --with markdown python twitter_data_news_blog/analysis/render.py   # refresh tables, build post.html
```

`analysis/stats.py` holds the estimators; `analysis/dedupe.py` holds the copy-paste clustering, the commercial-intent word list and the account-age decoder; `data/results.json` holds every number quoted here. Only daily aggregates are published. The per-post exports carry no text or ids, but date, likes and repost counts together can identify individual posts, so they stay private, as do the source databases, the raw X API responses and the hand-label file.
