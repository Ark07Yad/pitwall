# Logbook

Running notes on what was built, what broke, and what the data taught me.

---

## 2026-12-08 — The archive closed, and the calendar that ran out

**The task was mechanical: put 2027 in the calendar and refit the history on the full 2026
season.** Neither could be done as planned.

**The calendar.** `race_calendar.json` ended at Abu Dhabi, and `--install` only looked at the
current year, so run in December it found nothing to schedule. The 2027 calendar was announced in
September, but no source FastF1 reads has its session times yet, and typing 24 start times from
press coverage is how a race gets armed at the wrong hour. So the job now keeps its own calendar. A
second launchd agent runs `--refresh` every Monday at 10:00: it fetches the schedule and, if a race
was added, dropped or moved, rewrites the calendar and reloads the race job. Once a season is over
it looks at the next. It will not reload the race job within twelve hours of a race or while
anything is recording, because reloading an agent kills the process it started, and that may be
the recorder. Re-running `--install` each season was the same remembering this job was written to
remove. A test caught one bug before it shipped: `load_calendar(path=CALENDAR)` binds its default
when Python defines the function, so the refresh read the real calendar rather than the test's.

**The refit.** Rounds 15–23 were never cached: their folders under `cache/2026/` were empty. Loading
one gave 401 on every file. F1 put its timing archive behind an F1TV login in October, 2025 races
included; FastF1 3.9 added the sign-in. A login is not something to automate here. But six of those
nine races were recorded live, and a recording is the feed the archive is built from.
`recorded_races.py` converts SignalR frames into FastF1's `[topic, data, timestamp]` lines and loads
them as `livedata`. Three things went wrong before it agreed with the archive:

- FastF1 takes the session start from the first line mentioning both `SessionStatus` and `Started`.
  In a recording, that line is the pre-race snapshot, which reads `"Started": "Inactive"`. A
  subclass reads it from the `SessionData` status series, as the archive does.
- FastF1 caches by race, not by source. The first "perfect match" was the cache answering for the
  recording. With an empty cache the recording failed to load at all, so recordings now load with
  the cache disabled, which also keeps them from being written into it as if they were the archive.
- A reconnect resends the whole state. FastF1 read `InPit: false` for every car as a pit exit: 18
  of them on lap 40 at Zandvoort. Dropping the resent snapshot was worse, at 128 wrong lap times,
  because it is also what restores what the socket missed. Cutting it to what the feed had not
  already said (`Known`) gave all 1,368 laps identical on eight columns.

The completeness check first counted blank lap times and flagged four races. They were safety-car
laps, and the archive leaves those blank too. Missing lap rows, the real sign of a gap, number zero
in all six.

**What the refit changed.** Seven races were added to every history file (Austin and Qatar have no
usable source). The rival model moved from 95 races and 3,128 stops to 99 and 3,256, and its odds
moved by less than their intervals. Abu Dhabi had changed its `Location` from "Yas Island" to "Yas
Marina", which would have split its history. `circuit_aliases.py` now reads recordings and reports
renames (same `Circuit.Key`, different name) itself; it re-derived the two renames already in the
table and found this one. Degradation lost a scale at Las Vegas (its fit is negative with 2026
added) and moved Baku from 0.92× to 0.65×. Kuala Lumpur is excluded as 9% wet. On the season
benchmark nothing moved outside noise. Seven of the scored races are now in the fit, so that run
is a check that nothing broke, not evidence of a gain.

**What it means for next season.** A race that is not recorded can no longer be rebuilt. The lid
warning (the open item 4) has gone from a convenience to the only line of defence.

## 2026-12-07 (afternoon) — Rivals never stopped

**The task was to measure two hand-set rival numbers, and measuring them found that neither was
used as the README said.** `rival_cover_chance` (35%) wasn't read anywhere. `rival_pit_jitter`
only applied to cars with a planned stop, and the only such cars were the one being advised and the
one car in an undercut check. `entries_from_state` gave every rival `planned_pit=None`. So in every
forecast and pit call since the simulation was written on 28 July, no rival ever stopped. A car that hadn't
pitted ran to the flag without paying the ~22 s. The README said rivals were "sampled from a
policy distribution". That was written to the plan, not to the code, and nobody checked it against
the code. It has been corrected.

**What replaced it.** A per-lap stop hazard, fitted on every dry car-lap of 2022–26 in the FastF1
cache: 3,128 stops in 101,915 car-laps across 95 races. A quadratic in race distance put 60% too
many stops in the first tenth of a race and 80% too many in the ninth. Piecewise-linear terms,
separate before and after the first stop, fixed that: every tenth is now within about 20 stops.
The undamped Newton fit diverged on bootstrap resamples, so the steps are now halved. Covering is
×1.45 [1.0, 1.7], and the car ahead of one that has just pitted stops next lap 7.5% of the time,
not 35%. A safety car is ×29.

**Two bugs in my own code, caught before they shipped.**
- The per-lap lookup table had its first-stint and later-stint rows swapped. A smoke test's stop
  probabilities moved when only the speed should have, and there is now a test that compares the
  table against the direct calculation.
- That same test first failed on its own mistake: it looked up the circuit under a raw name rather
  than the normalised key.

**Benchmark, with the model fitted on 2022–25 only so the 2026 races are out of sample.**
- Top-3 Brier 0.0507 to 0.0449 (CI [−0.0122, −0.0008], 11 of 17 races).
- Median position error 1.51 to 1.45, interval touching zero. Win Brier no better.
- Decisive "stop soon" calls 133 to 198 at the same 29–30% hit rate: 58 followed, up from 40.
- Biggest gain at Madring (position error 1.18 to 0.59); small losses in processional races.
- The model fitted through 2026, which is what ships, scores the same to the fourth decimal
  (top-3 Brier 0.0449 both ways), so the in-sample 2026 races aren't doing the work.

On by default; `--no-rivals` restores the old behaviour.

---

## 2026-12-07 — A season benchmark, and the cars that were never taken off the grid

**Why a benchmark.** The live scorecard mixes a dozen engine versions with whichever laps and races
each one happened to see. `scripts/season_benchmark.py` replays the 17 complete 2026 recordings
through one engine. It forecasts the whole field every second lap, makes a pit call for every third
car, and compares two versions race by race with bootstrap intervals over races.

**My first guess was wrong.** I thought expected positions lost to "order holds" because the lap
noise was too wide. The simulation was in fact under-dispersed: measured lap scatter is 0.60 s
(lag-1 +0.31), while the simulation uses 0.7 s, and widening it to 0.85 s changed nothing. The gap
came from something else entirely.

**Ghost cars.** `entries_from_state` kept retired cars and cars stopped on track. A car the pace fit
had not seen got a base pace of 0.0 s, faster than anything on the road. That was 110 of 924
entries in a sample, about one in eight. Live, a retired Alonso had p_win 0.035 and p_points 0.12
at Mexico City. The flags are current, not sticky: Albon at Catalunya was flagged on laps 39-45 and
then raced again, so the fix reads each lap's state rather than remembering a retirement. Retired
and stopped cars are now dropped, and a running car with no fit gets the field median. In the
benchmark, mean position error went from 1.55 against a baseline of 1.42 (a loss) to 1.55 against
1.63 (a win). The baseline moved, not the model: the ghost rows were the baseline's free points.

**The live ledger is left as written.** The scorecard now drops forecasts made at or after the
first lap of a car's final run out of the race, which is 517 rows. Live position error goes from
1.60 against 1.37 to 1.60 against 1.60. Mexico City (1.73 against 1.78) and Abu Dhabi (1.43
against 1.50) now beat the baseline.

**Pace error.** `scripts/measure_pace_noise.py` puts the persistent error, a car's pace relative to
the field over ten-lap windows against the fit, at 0.31 s (median over 17 races). It is drawn once
per car per run. At 0 the random stream is unchanged, so old results reproduce. Top-3 Brier
0.0525 to 0.0507 (CI [-0.0041, -0.0001], better in 11 of 17 races), points 0.0890 to 0.0875.
Position error and pit calls don't move (40 of 133 "stop soon" followed against 38 of 134). It is
on by default; `--hand-set-dynamics` turns it off.

**Median.** Forecast rows now carry `median_position` beside the mean, and the scorecard grades
both once there are live rows that have it. In the benchmark the median beats the mean by 0.04
places.

---

## 2026-12-06 (evening) — Dirty air, fitted rather than filtered; and a correction

**The 25 November entry was wrong about what this would buy.** It said the traffic filter threw
away the laps a train race is made of, and that a dirty-air term "would have kept most of those 404
laps" - implying Las Vegas would have spoken earlier. It keeps the laps. It does not open the race:
with the term, Las Vegas is usable from lap 28 rather than 32, and across 18 recordings the fit is
usable on 531 of 956 race laps against 509. What silences the first stint is that fuel and tyre
wear are one column until the field staggers its stops, and laps in traffic are first-stint laps
like any other.

**What the wake costs, measured first.** Against fits on clean-air laps, residuals of the dropped
laps by gap: +0.55 s under half a second, +0.17 s from 0.5 to 1.0, nothing from 1.0 to 2.0. Two
thirds of what the 2 s filter threw away was clean air. The term is a ramp to zero at one second,
fitted per race: +0.01 at one 2026 race, +0.3 at Las Vegas, +0.9 at Abu Dhabi, +2 at Zandvoort, +3
at Monaco. A negative coefficient - faster in a wake - is refit away, as a negative cliff is.

**Where it earns its place is the forecast.** `scripts/dirty_air_corpus.py`, paired on the same
states and seed: top-3 Brier 0.0617 to 0.0566, points 0.0859 to 0.0813, position error 1.83 to
1.77, better in 12 of 17 races, each interval clear of zero when resampled by race. 125 of 627 calls
changed; decisive "stop soon" calls went from 22 of 72 followed to 18 of 61, which at these counts
is no change. Switched on in the engine, `strategy` and `backtest`; `--no-dirty-air` is the old
behaviour.

---

## 2026-12-06 — Abu Dhabi: the first live race that grades the pit calls, and Qatar lost to a shut lid

**Qatar is gone.** The auto-arm job logged "THE LID IS CLOSED" at 13:08 and again at 15:44; the Mac
slept through the start and the engine only connected at 16:45. The recording is 0.5 MB with 11
laps of 57 in it, no call was made, and the recorder was stopped by a signal at 17:59. There is
nothing to score. The job's warning fired twice, so it saw this coming and could do nothing about
it: a closed lid sleeps the Mac whatever `caffeinate` holds.

**Abu Dhabi is whole.** Laps 1-57 of 58, no gap in the stream from the start to the flag, no sleep.
(The lid was shut again when the job armed at 12:30 and the battery had been at 3% - it was opened
at 12:45, a quarter of an hour before the start.)

**Calls from lap 20, and traffic again is why.** By lap 15, 178 of 273 laps were within the 2 s
traffic threshold; the fit could not separate tyre from fuel until lap 19. That cost the first
stop window: 13 of the race's 34 stops came before the first call.

**After that, the field calls had something to grade.** 768 live calls, 578 clear on timing, 123 of
them "stop within 3 laps"; 40 of those 123 were followed against a 12% base rate. The calls are
not independent - a car told to stop on four laps running is one opinion, not four - so grouped
into runs per car: 25 runs of "stop soon" across 18 cars, 13 followed by a stop within 3 laps of a
call in the run. Of the 20 stops from lap 21 on, 12 had a "stop soon" call in the three laps
before. One race, two-stop strategies at a circuit where stops are cheap; a start, not a result.

**Forecasts.** 858 field forecasts: win +40.8%, top 3 +36.9%, points +21.8% against the baseline.

---

## 2026-11-25 — Las Vegas: a complete recording, and a race decided before the engine could speak

**The recording is whole.** 10.4 MB, laps 1-49 of 50 (the last lap never produces a record), the
stream unbroken from the start to the flag; one dropped connection at lap 26 came straight back.
The auto-arm log reports 217 minutes asleep across nine naps, and this time the power log reaches
far enough back to say why: the first sleep, at 05:46, is `Clamshell Sleep` on battery - lid shut
and charger out, sixteen minutes after the last call. Every nap was after the race. Austin's sleep
was probably the same thing; São Paulo's cannot be proven, and its ledger shows what it cost:
seven decisions, laps 57-63 of 71.

**No calls until lap 33, and the refusal was right.** The pace fit refused every lap before 32:
"tyre age and race lap cannot be told apart", a driver spread of 77 s, a fuel trend of 18 s/kg. Las
Vegas ran in trains - by lap 28, 404 of 566 laps were within the 2 s traffic threshold of the car
ahead, median interval 0.96 s - so a lap gave four to eight clean laps before the safety car, and
two to four after it. The safety car (laps 16-24) took the rest, and 20 of the 21 stops: fifteen on
lap 18. By the time the fit could separate tyre from fuel, the race's one decision had been made.

**So the race the field calls were built for graded almost nothing.** 342 live calls, 319 clear on
timing, against a base rate of 0/319 - nobody stopped again. Four said "stop within 3 laps" (Gasly
three times, Piastri once) and none was followed. São Paulo's one clear stop call was. That is 1 of
5 live, against an 11% base rate - five calls, which says nothing yet either way.

**What this points at.** The traffic filter throws away the laps a train race is made of. Dropping
them is right for a fit that has no term for dirty air; the fix is the term, not a looser
threshold - a pace penalty for following inside the threshold, fitted alongside the tyre and fuel
effects, would have kept most of those 404 laps. Not started.

---

## 2026-11-04 — Passing and safety cars, measured

**Two hand-set numbers sat where pit decisions are closest**: a car held behind another passed with
probability 0.18 a lap plus 0.35 per second of pace edge, at every circuit; and every
neutralisation was a full safety car that bunched the field once and made a stop cost 55% of a green
one. `scripts/fetch_race_dynamics.py` now measures both from the 107 cached races of 2022-26.

**Passing**, on 17,123 green laps where a car started within a second of the one ahead, its edge
taken from a clear-air pace fit of the race. Monaco 0.02 a lap, Marina Bay 0.06, Barcelona 0.33,
Yas Island 0.33 - a seventeen-fold spread the old rule set to zero. Three decisions, each checked:

- *Fit the simulation's rule, not the raw rate.* A pinned car only rolls on laps it closes back in,
  Phi(edge / sqrt(2) x lap noise), about half of them for an even pair. A test builds data from a
  known rule and shows the raw rate reads half the base.
- *Level from the current era, track from all five.* 2022-25 fits 0.084 + 0.231/s; 2026 alone
  0.169 + 0.122/s. Pooled, this season's races would be simulated with last season's cars.
- *Shrinkage estimated, not borrowed.* Race-to-race scatter within a circuit is large (Baku: 0.02,
  1.44, 0.02, 1.50 of its era's average). Within-circuit over between-circuit variance gives 1.7
  races on a log scale; pit loss's flat 2 on an arithmetic scale had pulled Monaco from 0.03 to 0.42.

**Neutralisation**, every stop against the field on its own two laps. The method reads green stops
at 22.1 s against the pit-loss constant's 22.17 - the check that it measures what it should. SC
stops cost 72% (121 stops, 23 races), VSC 77% (162, 30). A safety car lasts 5.3 laps, a VSC 3.5;
44% of neutralisations are VSC only. The first cut counted a stop as SC only if both laps were
entirely under it, which dropped nearly all of them: cars dive in on the deployment lap, which is
part green.

**72% is dearer than the old 55% only over the stop's two laps**, and that is what made the
simulation change necessary. The queue keeps closing up behind a safety car, so a car that stops
rejoins at the back having lost places, not time; the simulation bunched the field only on the
deployment lap. It now bunches on every safety-car lap and never under a VSC. A test sets both
against one race: the stopper finishes ahead 46% under a safety car, 4% under a VSC, 29% under the
old once-only bunching.

**Does it change calls?** On six 2026 races, the same 160 calls: a reseed alone changes 27 (17%),
measured numbers 53 (33%), passing switched off 56 (35%). Across fourteen races, 80 of 333 changed -
38 stop/stay (20 to stop, 18 to stay), 34 timing, 8 tyre only. Half is noise; the rest is about as
large as removing passing, against 2% for the degradation refit. Without the reseed run the 24%
headline would have been quoted as the effect, and half of it is not.

**And the reseed is a finding by itself:** at 1,000 simulations, one call in six turns on the random
draw. That is the "no clear call" population, and the reason grading uses `decisive` and
`soon_margin` rather than the label.

Not done: whether the changed calls are *better*. São Paulo is the first race on the new model.

---

## 2026-11-03 (evening) — Advising the whole field, and two things that stood in the way

**Every live call from Zandvoort to Mexico City was for the car in P1.** With no `--driver` the
engine advises the leader, and the leader is the car least likely to be told to stop - so 106 live
calls held not one clear "stop soon" to set against what a team did. Now, once the focus call is
out, every other running car is advised from the same fit, written with `focus: false` and
committed once a lap. Measured at 1,500 simulations on Mexico City: 15-20 s for a full field
mid-race, under 1 s at the end, against laps of about 80 s.

**First obstacle: a stop call is almost never "decisive".** Run across the field at Mexico City,
laps 32-42: 52 calls said stop within three laps, and not one was decisive; every stay-out was, by
one to three places. `margin` is the gap to the *next* option, and for a stop that is the same stop
on another compound - "now on MED" against "now on HAR", hundredths apart. Right about the option,
silent on the question a team's stop can settle. Every call now records `soon_margin`: best stop
within three laps against best option that is not. Grading (`stop_calls.py`, the scorecard) uses it
where present and falls back to `decisive` on older rows, which is what they recorded.

**Second obstacle: the field pass stopped the feed.** The first version ran it inside
`_maybe_advise`, and `run` awaits that before reading the next message. Replayed through the
dashboard, the event count stood still for every pass and jumped by a thousand afterwards - live,
that is F1's connection unread for twenty seconds a lap. The cut-off at a new lap could never fire
either, because the lap number could not change. It now runs as a task beside the feed, from
entries, fit and retired list taken while ingest is paused for the focus call, and git commits from
the different threads share a lock. Re-checked in the replay: events flow throughout, and at 8x -
laps of ten seconds - each pass covered 8-10 cars before giving way, as designed.

The focus call itself still pauses ingest for its second. The code's own comment said it did not
("ingest keeps flowing while this runs") and has been corrected. It is how every race so far ran,
and it is what lets that call see a state nothing is changing underneath it.

Replayed through Mexico City, the field made 35 clear "stop within three laps" calls and the team
stopped in 22, against a base rate of 16%. Many of those stops are the lap-43/44 safety car and red
flag, where everyone stopped, and it is a replay - a check that the calls are gradable, not evidence
they are good. São Paulo is the first race that can say anything.

---

## 2026-11-03 — The front page was three months out of date, and every stop counted twice

**The README's scorecard was hand-typed from the Hungarian GP** - 28 backtest calls, +8.5% top-3
skill - and had sat there since August while Zandvoort, Baku, Austin and Mexico City were recorded
live. It undersold the project by most of its evidence, and a hand-typed table could as easily have
left out the bad weekends. `scripts/scorecard.py` now builds it from every ledger in `predictions/`
and `reports/results.json`, and `tests/test_scorecard.py` regenerates the block and fails if the
README disagrees. Recordings stay local, so the results file - classification and stop laps per race
- is the committed half; CI needs nothing else.

What it says, live races only: **1,254 field forecasts across three races, top-3 skill +41.7%,
points +29.7%, win -4.2%**, and a mean position error worse than the hold-position baseline in every
race (1.69 against 1.46 pooled). The probabilities beat standing still; the point estimates do not.
Latency: 106 live decisions, p99 1.43 s, none over the 2 s budget.

**And one thing it says that nobody had looked at: every one of the 106 live calls was for the car
in P1.** All 39 decisive ones were "stay out". So no live race has yet produced a "stop soon" call
to grade, and the pit-call side has only ever been graded on backtests. That is a gap in the
evidence, now printed on the front page rather than discovered by a reader.

**Building it found a counting error in `stop_calls.py`.** It read stops from `entered_pit`, which
is set on the in-lap *and* the out-lap, so every stop counted twice and a call made the lap after a
car had stopped scored as followed. Stops are now the lap before the stint changes
(`pitwall.laps.stop_laps`), which also keeps Mexico City's lap-43 stops apart from the lap-44
red-flag tyre change. On the twelve collinearity ledgers - 1,243 decisive calls - "followed" drops
from 36% to 28% and the base rate from 8.9% to 6.4%. The 5 October figures (44% against 10%) used
the old count and their ledgers were not kept, so they cannot be recounted. They are corrected in
place in the README, `pace.py` and `stop_calls.py`: both rows are high, by the same mechanism, and
the gap between them is what kept the prior off.

**Austin's recording ends on lap 56 of 56 and still has most of the race missing.** It woke for the
flag. "Complete" now means every lap from 2 to N - 1 closed into a record (the last never does), so
Austin's forecasts are graded against F1's published result, which its recorded order matches car
for car, and its two calls go ungraded against stops.

---

## 2026-11-02 — Austin slept, Mexico City did not, and the job nearly stood itself down

**Austin was armed on time and recorded almost nothing.** The job fired at 17:06, waited, passed its
dry run and started the launcher, all exactly as designed. The Mac was asleep for the race: it woke
for a few seconds about every fifteen minutes, so the dry run took eighteen minutes and "armed"
forty-one. The recorder saw 11 of 56 lap counts, 2.0 MB, two live calls. The job then reported
"recording" and "finished". A closed lid is the likely cause and not a proven one, since the log no
longer reaches back to when that sleep began; on 31 October the same log does say `Clamshell Sleep`,
and today's notification woke the Mac fully where Austin's did not.

**Mexico City is the first race the job has run start to finish.** Lid open: armed at 19:30, 12.9 MB,
laps 1–71, no gap once running, no feed drop, no relaunch, no sleep. Forty live calls and forty field
forecasts, each in its own commit, the last at 22:22:37, before the flag at 22:23. It was also the
first live race under the standard-error guard: refused through lap 30, accepted at 31 as the trend
tightened from 0.045 to 0.009 s/kg, with the hard-tyre break-even at lap 47. A real window.

Whole-field forecast against "the order holds": win +51.2%, top three +41.2%, points +33.7%, position
error 1.69 against 1.50. Two reasons to read that with care. It is one race, with a VSC, a red flag
and two safety cars. And the calls after the red flag came from a fit that takes no notice of one,
where the pooled history excludes such races; that is the wet-phase problem in another form, and it
is open.

**The report's headline verdict on this race is wrong.** It says the model lost to the baseline, because
the leader-only ledger gave a perfect baseline: both leaders finished in the top three. Also open.

**CI went red on the push, and it was mine.** CI lints the whole repository and I had only ever
linted `src`, `tests` and `scripts`, so the two evidence scripts in `reports/collinearity/` were never
seen. Lint runs first, so the 13 October guard and auto-arm tests had still not run on CI. Excluded
from lint, not reformatted, because they are a record of what produced the numbers.

**A rehearsal of the São Paulo firing found the worst bug yet.** "A recorder is already running -
leaving it alone", with nothing running. `recorder_running` was `pgrep -f` on the text, so it matched
the shell running the rehearsal, whose command mentioned those words. Any terminal, editor or `grep`
on race day would have stood the job down, with a notification that sounded responsible. It had only
ever fired correctly because nothing happened to mention the launcher at the moment it looked. It now
compares the program and the script, and was checked against the real process table both ways: this
shell ignored, a live launcher seen.

**Sleep is now reported.** The job watches the clock while recording: a jump means the Mac slept. The
lid is reported at each firing, each nap as it is noticed, and the last notification reads "recording
has gaps" rather than "finished". It still cannot prevent any of it.

One of mine, for the record: the `caffeinate -t 21240` started by hand on 1 November was still holding
the Mac and its display awake twenty-one hours later, sixteen hours past its timer. I do not know why,
and have stopped it. The job's own hold is tied to its process and cannot do that.

---

## 2026-10-13 (later) — The guard reads the right thing, and the recorder arms itself

Two things came out of the Singapore write-up above: a guard that a tyre
allocation walked past, and a race lost because a person had to remember. Both
are changed tonight.

### The guard

**What it was reading.** A correlation of tyre age and race lap pooled across
every car, refused above 0.85. At Singapore three cars started on used tyres,
the offset between cars diluted it to 0.847, and a field with nobody on a second
stint was accepted. The fit has an intercept per driver and never sees a constant
offset between cars. The guard was measuring something the fit does not.

**Three candidates for what it should read**, measured on every lap of twenty
recordings that passes all the other guards:

- the same correlation taken within each driver;
- how much of the race-lap column the rest of the design explains — the multiple
  correlation, which is the quantity identifiability actually turns on;
- the standard error of the trend itself.

The original calibration asked how often the trend came out physically
impossible. That test no longer discriminates: the seconds-per-kilogram guard
added on 30 September refuses impossible trends before this one is reached. So
the question became how far each lap's trend sits from the one the same race
measures by the flag.

**The second candidate looked right and was not.** Banded by multiple R the calls
fall off a cliff above 0.95 — +28% to +49% top-3 skill below it, −13% above — and
I was about to set the line there. Then I ran the existing synthetic fields
through it. One of them has all twelve cars stopped a lap apart: 99% of its
race-lap column is explained by the rest of the design, the limit would refuse
it, and it recovers its known trend to 0.002 s/lap. Collinearity is only one of
three things that decide whether a trend is known. The other two are how many
laps there are and how noisy they are, and five hundred quiet laps do not care
that they are nearly collinear.

All three together are the standard error of the trend, which is also in the
units of the thing being guarded. On the same fixtures it reads 0.079 s/lap where
the fit misses truth by 0.06, and 0.004 where it misses by 0.002.

**Calibrated twice, and the two disagree about where.** Against each race's own
end-of-race trend, 537 laps:

| trend se, s/kg | laps | more than 0.02 s/kg out |
|---|---|---|
| under 0.005 | 186 | 1% |
| 0.005–0.010 | 189 | 18% |
| 0.010–0.015 | 55 | 64% |
| over 0.015 | 107 | 59% |

And on the calls — 92 laps backtested for this in twelve races, plus the
Singapore and Kuala Lumpur ledgers, 2,336 rows:

| trend se, s/kg | cells | top-3 skill | position error over baseline | decisive |
|---|---|---|---|---|
| under 0.005 | 38 | +32% | +0.13 | 72% |
| 0.005–0.010 | 33 | +45% | +0.13 | 66% |
| 0.010–0.015 | 11 | +39% | +0.24 | 63% |
| 0.015–0.020 | 5 | −1% | +0.29 | 48% |
| 0.020–0.030 | 10 | −14% | +0.65 | 48% |
| over 0.030 | 12 | +17% | +0.90 | 43% |

The trend starts drifting at 0.010; the calls hold to 0.015. Calls are what is
published, so the line is **0.015 s/kg**: 82 cells kept at +40%, 27 refused at
+4% with five times the position error. It is close to the 0.013 by which the
trend differs between races, which gives it a reading — past it, a race knows
its own trend no better than assuming an average race would.

The top band is not clean, and I am not going to pretend it is: twelve cells
above 0.030 score +17% on top-3. Their position error is the worst in the table
and fewer than half their calls are decisive, and a top-three forecast on a
dozen cells is mostly the leaders staying where they are. But it is a positive
number in a band I am refusing, on a small sample.

**What it does.** Across the twenty recordings 581 laps are accepted where the
pooled limit accepted 667 — 13% fewer, nearly all of them the first laps after a
field starts to stop. One lap is newly accepted. Singapore is refused through lap
24 and accepted from 25, where the calls turn good and where Saturday's
prediction put it. The refusal now counts down as the race learns its trend:
"known only to within 0.034 s/kg" at lap 17, 0.022 at 20, 0.016 at 24, against
the 0.015 it needs.

The pooled figure is still computed and shown. It decides nothing.

**This is the third guard to stand here.** A count of stints that could not
fire; a pooled correlation that could be diluted; now the error bar on the
quantity itself. Each of the first two was a proxy for the third, and each was
found out by a race rather than by a test. There is a test now with the
Singapore shape — every car on its first stint, a few on used tyres, the pooled
figure under the old line — and one for the opposite case.

**And a lesson about evidence I should not have needed twice.** The ledgers
behind the 5 October trend-prior result were in a scratch directory; a week
later they were gone and only the summary survived. Tonight's are in
`reports/collinearity/` with the scripts that read them.

### The recorder

`scripts/auto_arm.py --install` schedules a launchd agent for every remaining
race. A firing does what the runbook tells a person to do, in the runbook's
order: find the race, say so, hold the Mac awake, wait until thirty minutes
before the start, run the launcher's dry run, and start the launcher only if that
says OK. It stays with the launcher rather than leaving it behind, so stopping
the job stops the recorder through its own trap and the feed connection is
closed. It refuses to start anything while a recorder is already running.

Three decisions worth recording:

- **Two firings a race, three hours and thirty minutes before.** launchd will
  not start a job that is already running, so the second only acts if the first
  never did. launchd also runs a missed firing on wake, and a firing up to 150
  minutes after the start still arms: half a race is worth having.
- **Las Vegas is 04:00 Irish.** Three hours before that is 01:00, when nobody is
  awake to be told to leave the lid open. Races before 09:00 also fire at 21:00
  the evening before.
- **The start is asked for, not assumed.** Qualifying moved half an hour last
  week. Each firing asks FastF1 and follows the answer.

Verified past the point where the last attempt at this failed. On 5 September
launchctl accepted a hand-written plist with a raw ampersand in it that would
never have fired. This one is built with `plistlib`, passes `plutil -lint`, and
— the check that was missing then — has actually been run by launchd:
`kickstart` gave `runs = 1, last exit code = 0` and a log line reading "no race
near; nothing to do". The firing logic was also run under a bare environment for
half an hour before Austin, three hours before, and a year after.

What it cannot do is open a closed lid, and it does not prepare a race: no
runbook section, no check of the circuit name. A recording nobody prepared for
is still better than the one that was not made.

---

## 2026-10-13 — Singapore, unrecorded, and the guard it would have embarrassed

The Singapore Grand Prix was not recorded. Nothing failed: the launcher was
dry-run on Saturday night, the runbook had the command, and nobody ran it on
Sunday. This is the second race lost that way — Monza was the first — and the
third with no live ledger in five.

**What is gone and what is not.** The live ledger is gone: a commit timestamp
proving a call preceded its outcome cannot be made afterwards. The race itself is
not. `fetch_recording.py` rebuilt it from F1's archive — 69,603 events, 9.2 MB,
`LapCount` 0–62 with none missing, `SessionStatus` through `Finalised`.

**The race.** Dry throughout: a 5% rain risk, no rain flag in 160 weather
samples, softs and mediums only. Started on time at 13:03 Irish, one VSC on
laps 8–9 and one late, all 62 laps run. Verstappen from Leclerc and Antonelli.
Saturday's wet sprint did not repeat.

**This backtest is the strongest the project has, and still not a live one.**
The rows are stamped `a3f6038`, the commit pushed on Saturday night. Unlike
Kuala Lumpur's, the model that made these calls was fixed before the race, and
the expectations were written down first. It lacks only the timestamps.

220 calls at ten laps, scored in `reports/2026-singapore.md`: Brier top-3 skill
**+49.4%**, points **+31.1%**, mean position error 1.70 against the baseline's
1.20. Calibration is the best yet in the bands that matter — said 70.4%, 70.6%
happened; said 95.3%, 81.8% happened.

**What I predicted, and what happened.** On Saturday: silence to about lap 25,
then five or six laps of window before the break-even at lap 31. The fit was
usable from **lap 17**. Eight laps early is not the model doing better than
expected. It is a guard measuring the wrong thing.

**The guard.** `MAX_AGE_LAP_CORRELATION` refuses a fit while tyre age and race
lap are more than 0.85 correlated — the field on one stint. It computes that
correlation pooled across every car. At lap 17 it read **0.847**, and the fit
was accepted with *no driver on a second stint*:

| lap | pooled r | within-driver r | drivers on a second stint | trend, s/kg |
|---|---|---|---|---|
| 12 | 0.897 | 0.981 | 0 of 12 | refused |
| 17 | 0.847 | **0.952** | 0 of 17 | 0.108 |
| 20 | 0.822 | 0.946 | 0 of 19 | 0.078 |
| 23 | 0.746 | 0.881 | 1 of 20 | 0.068 |
| 26 | 0.639 | 0.756 | 4 of 21 | 0.056 |
| 31 | 0.477 | 0.550 | 7 of 21 | 0.039 |
| 36 | 0.156 | 0.170 | 15 of 21 | 0.029 |

Three cars started on tyres already three laps old — a sprint weekend leaves
used sets — and that offset *between* cars is what pulled the pooled figure
under the line. But the fit has an intercept per driver, which absorbs any
constant offset; what decides whether fuel and wear separate is the correlation
*within* each driver, and that was 0.95. The trend shows the same thing the
drying margin was calibrated on: 0.108 s/kg at lap 17, relaxing lap by lap to
0.029 once the stints had actually staggered.

Within-driver, the fit clears 0.85 between laps 23 and 26 — where the
prediction put it, and where 2024 and 2025 did.

**And the rows it let through are the bad ones.**

| laps | top-3 skill | position error, model / baseline | decisive |
|---|---|---|---|
| 17, 20, 23 | **−129%** | 2.48 / 1.48 | 5 of 66 |
| 26, 29, 31 | +72% | 2.10 / 1.67 | 24 of 66 |
| 36 onwards | +64% | 0.80 / 0.64 | 57 of 88 |

At lap 17 the engine told 22 of 22 cars to stop and meant it for one. That is
the signature measured on 5 October — Baku, lap 10, trend held by a prior, 22 of
22, one decisive — arriving here with no prior at all. Last week's finding was
that calls on a one-stint field are right one time in ten. This race shows the
guard built to refuse them can be talked past by a tyre allocation.

So had it been recorded, the live ledger would have opened with eight laps the
engine should not have spoken on. The threshold itself is not in question; what
it is applied to is. It was calibrated on the pooled figure, so moving it to the
within-driver one means measuring the knee again rather than reusing 0.85. Not
changed here.

**The call.** For the leader the engine said "pit now", without conviction, at
every sampled lap from 17 to 31 — margins of 0.00 to 0.10 places — and "stay
out", decisively, from 36. Verstappen stopped on lap 31. Across all cars the
decisive "stop within three laps" calls numbered five, three followed by the
team; too few to read.

**The actual failure is that a person has to remember.** A reminder was set after
Monza and expired with it. Five races in, the recorder has been armed by hand
three times and forgotten twice. The launcher is tested; the step before it is
not a step a machine takes.

---

## 2026-10-10 — The night before Singapore: a wet sprint, and what to expect written down first

Saturday, 21:17. Every session before the race has run, so tomorrow's assumptions
can be checked against this weekend's feed instead of last year's.

**The name resolves, on this year's feed.** The sprint sends `Circuit.ShortName:
Singapore`; the reducer records it and it normalises to `Marina Bay`. All four
models are fitted and the `unfitted` stamp is blank. This is the Kuala Lumpur
check with the opposite expected answer, and it is cheap enough that it should be
run every race weekend rather than only when a name looks odd.

**Today's sprint was wet from start to flag.** Race control posted an 80% rain
risk, then `DELAYED START`, then formation laps behind the safety car; the sprint
began 36 minutes late and all 290 laps were on intermediates. Qualifying four and
a half hours later was dry on softs. So this was a late-afternoon shower, and the
race starts at 20:00 local, between the two sessions.

**Sunday's code was run over it as a rehearsal.** It refuses every lap and says
why — *"the track is wet - 15 of 15 cars ran lap 6 on intermediate or wet tyres,
which the model has no rates for"* — and logs nothing. Six days ago the same
situation produced a pace spread and a trend and no named cause.

**Two delayed starts in two race-format sessions** — 93 minutes at Kuala Lumpur,
36 here — so the arm is for 300 minutes rather than 210. The launcher's deadline
is fixed when it starts, and the cost of a longer one is an idle connection after
the flag; the cost of a shorter one was nearly the last three minutes of a race.

**What to expect, before it happens.**

- *Dry:* silence to about lap 25, then five or six laps in which a stop can still
  be recommended, the break-even being lap 31 of 62. If the field runs one long
  stint, as in 2023, no window.
- *Wet start:* very probably an empty ledger. No call on wet tyres, none for six
  laps after, and then a field on one stint taken together — which took until lap
  31 to separate at Kuala Lumpur, and lap 31 is where the window shuts here.

Either way the engine advises the leader only, so the committed rows will be few.
An empty ledger tomorrow would be the second in a row, and after Monday's
measurement it would not be a fault: on the laps the engine declines, its
decisive stop calls were followed 10% of the time.

Dry run for the 12:45 arm passes under bash 3.2. 464 tests pass. Nothing is
recorded yet under tomorrow's name.

---

## 2026-10-05 — The fix that worked as a fit and failed as a call

Three races in a row have lost their decision window to the same thing. For a
car that has not stopped, tyre age *is* the race lap, so the pace fit cannot tell
fuel burn from tyre wear until the stints stagger: Baku silent to lap 41, Spa
2025 to 37, Kuala Lumpur to 31. I have called the fix "obvious" in this file
twice. Today it was built, and it is not going into the engine.

**The fix.** Hold the race-lap trend with a prior, and take tyre wear as what is
left over. It goes in as one pseudo-observation on the race-lap column rather
than as a switch, so where a race can measure its trend hundreds of laps outvote
it, and where age and lap are one column it decides. The prior itself is
measured: across the 13 recordings whose end-of-race fit identifies the trend, it
sits at a median of **0.040 s/kg, sd 0.013** — the top of the published
0.030–0.040 fuel band, which is what fuel plus a little track evolution should
look like.

**As a fit, it does what it was built to.**

- Synthetic one-stint field, rank deficient without it: wear recovered at +0.058
  against a truth of +0.060.
- A prior wrong by 0.02 s/lap leaves the wear wrong by exactly 0.02. That is the
  limit of the method and there is a test that says so.
- Laps that contradict it still win: fed a −0.6 s/lap race it fits −0.58 and is
  refused. The prior decides where the data are silent, not where they disagree.
- Where a race measures its own trend, the prior supplies a median 7% of it.
- Against each race's own end-of-race degradation, the held fit is closer than
  the pooled prior alone on 72% of 276 laps — 61% in laps 6–12, 86% by 31–45.

First usable lap moves from 41 to 10 at Baku, 31 to 15 at Monza, 42 to 11 at
Singapore 2023. On coverage alone this is the biggest improvement the engine has
had.

**Then the test that is not about the fit.** Eight races, backtested only on
laps that speak *because* the trend is held — 855 calls — against "the order
holds":

| calls made at | rows | top-3 skill | points skill | position error, model / baseline |
|---|---|---|---|---|
| first quarter | 193 | **−60.5%** | −3.9% | 4.51 / 3.01 |
| second quarter | 514 | −9.1% | +14.7% | 3.27 / 2.51 |
| after half distance | 148 | +34.6% | +9.0% | 2.71 / 2.35 |

**And the control, which is what makes that a finding.** Six races where the
free fit was already usable early, run both ways on identical laps:

| calls made at | fit | top-3 skill | points skill | position error |
|---|---|---|---|---|
| first 30% | free / held | +15.7% / +17.8% | +1.2% / +6.2% | 3.47 / 3.38 |
| 30–50% | free / held | +12.0% / +11.9% | +28.7% / +29.7% | 2.90 / 2.86 |
| after half | free / held | +12.8% / +13.5% | +14.8% / +14.6% | 1.86 / 1.87 |

Same call in 588 of 696 rows. So the prior does no harm to a fit that was
already sound — and an early call is *not* bad merely for being early: with a
measurable trend, the first 30% scores +16%. What is bad is a call made while the
field is on one stint.

**A measure of the call itself.** The ledger grades a forecast of finishing
position, which is what a recording can settle and not what the engine is for.
`scripts/stop_calls.py` asks the nearest thing that can be asked of a call: when
the engine said "stop within three laps", did the team? My first version scored
the *named* stop lap against the real one and found the engine ten laps early —
which was the metric, not the engine. It can only name a stop ten laps ahead and
decides again every lap, so "lap +10" at lap 10 means "not yet". Scoring the
imminent call only, and only where the engine marked it decisive:

| | decisive "stop soon" calls | team then did |
|---|---|---|
| laps the engine already speaks on | 63 | **28 — 44%** |
| the same laps, trend held | 53 | 21 — 40% |
| laps that speak only if the trend is held | 69 | **7 — 10%** |

That is the number that decided it. A team's stop is not ground truth and 44% is
not a score — but the two rows are measured the same way, and one is four times
the other.

**Why, from one race.** At Baku through laps 10–25, with the trend held at the
prior, the race's own degradation comes out *negative*: mediums −0.042 to −0.014
s/lap, softs −0.073 to −0.024. Lap times were falling faster than the prior's
trend, because a street circuit rubbers in fastest at the start and the prior is
centred on what the trend is by the end. The fit then blends that toward the
pooled rate — twenty medium laps against a prior worth two hundred — and uses
about +0.03. So the call rests on the pooled prior, not on anything this race
measured, and it shows: at lap 10, one call of 22 was decisive and the median
margin was 0.02 places. Twenty-two cars were told to stop in a race that ran its
first stint to lap 39.

The fuel term was never the whole problem. The model has one straight line for a
trend that is not straight early on, and too few laps per car to know anyone's
pace.

**So the refusal stays, and it has a number now.** "Refusing is the feature" has
been in the runbook since August as a principle. It is now a measurement: on the
laps the engine refuses, its decisive stop calls would have been followed 10% of
the time, against 44% where it speaks. The mechanism is kept behind
`--hold-trend` on `backtest`, `strategy` and `window_sweep.py`, with its tests,
and the `TrendPrior` docstring leads with the fact that the live engine does not
use it and why. `reports/trend-prior.json` holds the tables.

**Singapore, with the engine as it will run.** The last lap a second stop can be
recommended on hards is about 31 of 62.

| year | fit stable from | with the trend held |
|---|---|---|
| 2022 | never — wet to lap 35 | never |
| 2023 | lap 42 | lap 19 |
| 2024 | lap 25 | lap 10 |
| 2025 | lap 26 | lap 11 |

Expect silence to about lap 25 and a window of five or six laps; in a 2023, none.
The right-hand column is how much earlier a fit could stand up. It is not when a
call could be trusted, and the runbook says so beside it.

**What this cost and what it bought.** A day, and no new laps for Sunday. Against
that: the first decision-level measure this project has had; a control showing
the engine's early calls are sound when its trend is measurable; a named cause —
early track evolution — for why the first stint resists fitting; and one fewer
thing I will describe as obvious. Spa 2025 is also now known to be a data
problem rather than a modelling one: its archive reports medium tyre ages of 1–8
across laps 19–30, where they should be 7–18.

One caveat on the scorer. Run on the two live ledgers it finds a single imminent
stop call in 64 rows, because the live engine advises only the leader. The track
record cannot be scored this way until it advises more than one car.

---

## 2026-10-04 — A race recorded whole, and an engine that said nothing

The Bahrain Grand Prix in Malaysia. The capture is complete, the name trap held,
and the live ledger for this race does not exist: the engine ran for the whole
afternoon and committed no call.

**The day.** Armed at 07:47 for an 08:00 start, after a dry run. `circuit: 'Kuala
Lumpur'`, 56 laps, every model `fitted: false` — Sakhir's 1.90x never came near
it. Then rain: `DELAYED START` at 07:42, a formation lap behind the safety car
at 08:40, `STARTING PROCEDURE SUSPENDED` at 08:45.

**The rearm, and what it saved.** The launcher's deadline is fixed when it
starts — 07:47 plus 210 minutes, 11:17. At 09:12, with the session still
inactive, the old launcher was stopped, confirmed gone, and a new one started on
the same recording and ledger for 300 minutes. Thirty seconds of an idle session
were lost to it. The race started at 09:33, ninety-three minutes late, and the
chequered flag fell at **11:20** — three minutes after the original arm would
have stopped recording. The runbook now has the procedure; until today it had
no answer to a delayed start.

**The capture.** 10.7 MB, 59,652 events, 17 topics. `LapCount` 1–55 with none
missing (one lap cut after the aborted start), `SessionStatus` through
`Finalised`, no feed gap over thirty seconds once the race was running, no
engine relaunch.

**And nothing in the ledger.** The fit could be attempted on 48 laps and was
refused on all of them:

- **38** by guards that have been there all season — a driver pace spread of 10
  to 61 seconds, intermediate "degradation" of +4.58 s/lap.
- **10**, laps 24–33, *only* by the seconds-per-kg guard added on 30 September.
  The old code would have committed live calls there on a race-lap trend of
  −0.62 to −1.28 s/lap: a drying track read as fuel burn at twelve to
  twenty-five times the real figure.

So the guard written four days earlier cost no legitimate call and kept ten
laps of illegitimate ones out of a committed record. That is its first live
race, and the first time a guard here has demonstrably protected the ledger
rather than the dashboard.

**But the silence was not all correct.** Most of the field ran laps 1–8 on
intermediates; under the lap-9 safety car everyone went to slicks; race control
declared normal grip on lap 15. Eight wet laps, twenty seconds slower, bent the
single race-lap trend so far that it was still −0.24 s/lap at the flag. Forty
dry laps followed and the engine sat through them reporting symptoms — a
spread, a trend — of a cause it never named. The pooled degradation history has
thrown out wet races since 28 August for exactly this reason. The live fit was
never given the same treatment.

**The fix is in the clean-lap filter**, which already decides which laps are
comparable and says why it dropped the rest. A wet phase is a different race: a
lap on intermediate or wet tyres is dropped, and so is a slick lap run before
the track dried. The second is the one that matters — the seven cars that
gambled on slicks set clean laps by every individual test, on a surface that no
longer existed by lap 15. The boundary is read off the tyres rather than the
rain sensor, at more than one car in ten, so a lone gambler does not move it.

**Getting the margin wrong first, again.** My first diagnostic refitted on
slick laps "from lap 16" and "from lap 20" and got a trend of 0.016–0.027 s/kg,
usable from lap 31. Those cutoffs were chosen after watching the race. The rule
as first built — dry from the lap after the last wet one — gave **0.060–0.116
s/kg** on the same race, usable from lap 33: the laps between 9 and 15 were on
slicks and still damp, and my hand-picked number had quietly excluded them.
Same mistake as the 0.75 threshold on 30 September, same correction: measure
it. Judged by how far the trend moves between the first usable lap and the
last, since a contaminated trend relaxes as dry laps dilute it and a sound one
sits still:

| margin | Kuala Lumpur 26 | Spa 25 | Zandvoort 23 | Montreal 26 |
|---|---|---|---|---|
| 0 laps | 0.053 | 0.022 | 0.043 | 0.074 |
| 2 | 0.053 | 0.009 | 0.053 | 0.076 |
| 4 | 0.026 | 0.006 | 0.033 | 0.047 |
| 6 | 0.002 | 0.006 | 0.033 | 0.027 |
| 8 | 0.023 | 0.005 | 0.033 | 0.039 |

Every race is better at four to eight laps than at none. Six is the middle of
that range, not an optimum — the Kuala Lumpur minimum is suspiciously sharp for
four races — and it has one anchor that is not mine: race control's `NORMAL
GRIP CONDITIONS` came on lap 15, six laps after the field left intermediates.
That message is the better instrument where it exists, and reading it is the
next step.

**Against eleven recordings**, filter off then on, usable laps:

| race | off | on | |
|---|---|---|---|
| Kuala Lumpur 2026 | 0 | 25 | stable from lap 31, 0.025–0.033 s/kg |
| Zandvoort 2023 | 23 | 20 | +7 in the dry middle, −10 during the rain |
| Montreal 2026 | 51 | 48 | the damp opening laps go |
| Spa 2025 | 18 | 7 | see below |
| Melbourne 2025 | 10 | 0 | all ten were fitted during rain |
| Silverstone 2025 | 4 | 0 | all four on intermediates |
| Singapore 2022 | 1 | 1 | |
| Montreal 2024 | 0 | 0 | |
| Baku, Hungary, Monza 2026 | 10, 52, 22 | 10, 52, 22 | dry: nothing moves |

**The total goes down, 107 to 101**, and that is the honest summary: this does
not buy more laps, it buys the right ones. Twenty-four of the forty-one laps
lost were fits made on wet-weather tyres the model has no rates for, from which
the engine would have recommended a slick.

**Spa is the real cost, and it is the Baku problem again.** After its wet start
the whole field took mediums together and nobody had stopped again, so each
car's tyre age is its lap number less a constant — an exact combination of the
race-lap column and the driver intercepts. The matrix is rank deficient until
second stops begin at lap 37. With wet laps left in, the fit was "identified"
only by comparing wet stints against dry ones, and its trend slid from −0.17 to
−0.09 as it relaxed. That is the unseparated first stint from 26 September
arriving by a different road, and the second race to argue for fixing the fuel
term to the physics prior. Kuala Lumpur itself is a third: on slicks from lap 9,
not stable until 31, for the same reason.

**It also explains a number from Tuesday.** The "impossible" −0.63 s/lap at
Montreal, laps 8–11, which the seconds-per-kg guard was written around: six of
twenty-one cars started that race on wet tyres. It was a drying track. The guard
caught the symptom; this is the cause.

**One limit, not fixed.** The feed's tyre data lags. When rain came back at
Zandvoort on lap 59 the regime did not turn until 62, and for those laps the
engine would have spoken from a dry fit. `Rainfall` would be faster and is
worse at knowing when it stopped mattering; using both is possible and not done.

**The backtest, and what it is.** `predictions/2026-bahrain-gp-in-malaysia-backtest.jsonl`
holds 154 calls at laps 31–54, scored in `reports/2026-kuala-lumpur.md`: Brier
top-3 skill +11.0%, points +18.0%, mean position error 1.76 against the
baseline's 1.57. Stop calls thin as the break-even predicts — six of 22 at lap
31, one by lap 48, against a last call of lap 32. In the 80–100% band it said
94.6% and 71.4% happened, on 21 rows: overconfident, in a race where a VSC and a
safety car at laps 43–51 reshuffled the order and every hazard was the field
average.

Read all of it as weaker than any backtest before it. The rows are stamped
`b31d123`, a commit made after the flag: not only did the recording already
contain the result, the model that made the calls was written by someone who
had seen it. It shows the filter produces a working engine on this race. It is
not a score.

**Two things written down beforehand, checked.** The break-even: lap 33 of 56
became lap 32 of 55, and the fit would have stood up at 31 — one lap inside it
for a hard, five for a medium. Friday's practice direction, that this circuit
degrades at 0.6–0.9x the field average: **not borne out.** The race's own
unblended dry-phase fit has hards at +0.137 s/lap and mediums at +0.092, 3.6x
and 2.0x the pooled rates, and softs at −0.139 — negative, because seventeen
cars took them under the lap-45 safety car and ran them only in the final sprint
on a rubbered track. One confounded race settles nothing either way, but what
it does say points up, not down. The practice estimator's direction was the one
thing I said survived its control, and it did not survive the race.

---

## 2026-10-02 — A race named for a circuit it is not held at, and a Friday that only gives a direction

Round 16 is the **Bahrain Grand Prix, held at Kuala Lumpur** — official name
*FORMULA 1 GULF AIR BAHRAIN GRAND PRIX IN MALAYSIA 2026*, country code BRN,
circuit Sepang. Sunday, 08:00 Irish. Two days out, and the first job was not a
model at all.

**The trap.** Sakhir is in every model here, at a **1.90x degradation factor** —
second-steepest of the twenty-one fitted circuits — and a 23.57 s pit loss. A
circuit name resolving to Sakhir would hand a track nobody has raced since 2017
the harshest tyre physics the pool contains. Being circuit-blind costs accuracy;
this would have cost *correctness*, and it would have looked plausible on the
dashboard the whole way.

So it was checked rather than assumed, from the FP1 archive:

```
Meeting.Name       Bahrain Grand Prix
Meeting.Location   Kuala Lumpur
Circuit.ShortName  Kuala Lumpur      <- what the reducer reads
Country.Code       BRN
```

The reducer records `circuit: 'Kuala Lumpur'`, which normalises to itself and
matches nothing. Every model will report `fitted: false`, and **here `fitted:
true` is the fault** — the inverse of the Baku check, where a false meant the
name had failed to resolve. Two tests now hold that line: one asserting no alias
may ever point at Bahrain's circuit, one asserting an unraced name falls back to
the pooled baseline rather than borrowing a neighbour's.

That is the whole of what had to be right before Sunday. The rest is what could
be improved.

**The practice estimator, built as specified and working.** `circuit_from_practice.py`
has carried its own obituary since 11 September: `fit_pace` reads the race-lap
number as a fuel proxy, practice resets fuel between runs, and the script
returned trends of +0.71 and +1.54 s/lap at Madrid and refused both sessions.
The docstring said what would work instead — long runs only, fuel corrected from
the physics prior, an intercept per run, no race-lap term — and that is now
`models/long_run.py`.

It recovers a known slope from synthetic practice to within 0.005 s/lap,
including on a scrubbed set, where fuel depends on laps into the run and
degradation on tyre age and the two differ by a constant. And on the real
session it returns a number where the old path returned nothing: **5.47x the
pooled shape, across 248 clean laps in 28 long runs at Kuala Lumpur.**

**Then the control, which took the number away.** Run against four circuits whose
factor *is* fitted from races:

| circuit | practice | race-fitted | ratio |
|---|---|---|---|
| Spa-Francorchamps | 3.31x | 2.03x | 1.63x |
| Catalunya | 7.98x | 1.38x | 5.79x |
| Monza | 5.19x | 0.78x | 6.66x |
| Suzuka | 9.72x | 0.81x | 11.95x |

A 7.3-fold spread. Demanding genuinely long runs tightens it to 1.8-fold — and
does so by dropping Spa, the circuit that disagreed most, for not having two runs
that long. The median conversion then moves from 4.6x to 8.0x depending on where
the cutoff is put. Choosing the cutoff that flatters the control is not
calibration, it is fitting the threshold to four points.

So no factor goes into the model, and `--calibrate` now prints the spread beside
the median so the next reader cannot take the median on its own. What survives
every variant is the **direction**: converted at any of them, Kuala Lumpur lands
at **0.6-0.9x** — mid-to-low degradation, measured the same way as the others.

That direction is worth having precisely because it contradicts the name. "Bahrain
Grand Prix" invites expecting a tyre-killer; Friday says this circuit is at or
below the field average. The model stays at 1.00x, which sits inside that range
anyway, so the honest default and the Friday estimate agree.

**The window, written down before the race.** A second stop on a 26-lap-old hard
needs 23 laps of remaining running to pay at the unfitted 22.45 s pit loss, so
the last lap a stop can be recommended is about **lap 33 of 56** — wider than
Baku's 26 of 51, the race being longer. The break-even arithmetic was checked
against Baku's published numbers first and reproduces them exactly (hard 25 laps,
medium 21), so the method is the runbook's and not a new one.

**And the risk that is new this week.** Since 30 September the fit refuses while
tyre age and race lap are more than 0.85 correlated. At Baku that did not clear
until lap 41 — past its lap-26 break-even — so under today's code the engine
would have had nothing to say inside the window at all. A hot abrasive circuit
over 56 laps should stagger its stops earlier than Baku's one-stopper did, but
that is an expectation. `model.age_lap_corr` is on the dashboard for exactly this:
if it is still above 0.85 at lap 33, the race had no decision window, and it gets
written up that way rather than as unexplained silence.

Dry run passed under bash 3.2 for Sunday's 07:45 arm.

---

## 2026-09-30 — One column pretending to be two, and a guard that could never fire

Four days ago the Baku recording showed the engine silent for laps 18–30 under
green running, and the neutralisation story only covered 31–39. This closes
that: the cause was that tyre age and race lap were the same number, and none
of the three guards that fired named it.

**The symptom made no sense on its own.** Median clean lap time *fell* through
the window — 109.5 s at lap 2 to 108.26 s at lap 28, about −0.046 s/lap, which
is what fuel burn looks like — while the fit reported a race-lap trend of
**+0.0726 s/lap** with negative degradation on both compounds (MED −0.0279,
SOF −0.0172; pre-blend, −0.1073 and −0.1441). Both halves are wrong and their
sum is right: least squares split one falling curve into a rising fuel term and
a tyre that improves with age, because nothing in the data said which was which.

**Why it could not tell.** At lap 30, 288 of 297 clean laps were in stint 0 —
pit entries only at laps 19, 20, 25 and 26. For a car that has not stopped,
tyre age *is* the race lap. Measured: `corr(tyre_age, race_lap)` was **0.9028**
at lap 30 against **0.4851** at lap 45, where the fit was usable.

**The guard for this existed and was dead code.** `MIN_STINTS = 2` counted
distinct `(driver, stint)` pairs, and a twenty-two-car field on its first set
already has twenty-two. It was 21 at lap 30. The warning it was written to
raise — "only one stint in the data, fuel and degradation are collinear" —
could not fire in any race, only in a single-driver fixture. It had been there
for three weeks looking like protection.

**Setting the threshold, and getting it wrong first.** I took seven folds where
fits had come out sound, found them at r = 0.38–0.56 against Baku's 0.90, and
put the line at 0.75. Then I ran the whole recording corpus: every lap that
passed all the *other* guards, scored against whether the trend it produced was
physically possible at all (fuel is 0.030–0.040 s/kg, so fuel plus track
evolution lives in roughly [−0.15, +0.035] s/lap).

| r(age, lap) | laps | trend outside the physics |
|---|---|---|
| 0.00–0.50 | 217 | 7% |
| 0.50–0.65 | 82 | 7% |
| 0.65–0.75 | 27 | 7% |
| 0.75–0.85 | 16 | 12% |
| 0.85–0.95 | 24 | 50% |
| 0.95–1.00 | 23 | 70% (median trend −0.35 s/lap) |

The knee is at **0.85**. Below it the failure rate is flat, so the correlation
carries no information there and refusing on it would have cost sound fits —
the 0.75–0.85 band holds laps 34–40 of the 2023 race at −0.04 to −0.09 s/lap,
which is exactly what fuel burn looks like. My seven folds had missed that band
entirely. A threshold set from folds picked by hand is a threshold set from my
own sampling; the corpus moved it, and the constant now carries the table.

**A second finding, and not the same one.** Of the laps whose columns *were*
well separated, 23 still produced impossible trends: Montreal laps 8–11 at
−0.63, −0.51, −0.31, −0.28 s/lap, Monte Carlo at −0.49. `MAX_POSITIVE_TREND`
guards the sign the trend should not have; the side it *should* have was
unbounded, so a fit claiming the car gained twelve times its fuel effect — 44
seconds of lap time across a race — passed every check and informed calls.
`implied_seconds_per_kg` has documented the right test since it was written and
nothing ever called it.

So the trend is now checked in the unit fuel sensitivity is published in, at
three times the top of the band, which leaves room for real track evolution on
a green surface. Seconds per kilogram and not seconds per lap because a 44-lap
Spa burns 1.6 kg a lap and a 78-lap Monaco 0.9 — the same lap-time trend is
ordinary at one and impossible at the other. What it costs, by race phase:

| laps | refused of otherwise-usable |
|---|---|
| 8–15 | 12 of 17 |
| 16–23 | 13 of 67 |
| 24–31 | 1 of 115 |
| 32–39 | 0 of 136 |
| 40–47 | 0 of 17 |

Nothing after lap 31 is touched, which is where the decision window sits at
most circuits. It refuses trends fitted on eight laps and leaves the race alone.

Re-sweeping the four Baku archives afterwards turned up the worst single case,
which had been passing quietly for as long as the recordings have existed: lap
15 of the 2024 race fitted **−0.9091 s/lap**, 0.662 s/kg, a car gaining nearly a
second a lap from burning 1.4 kg of fuel. It was usable before today.

**What the two together do to the corpus.** On laps 8–40 across 19 recordings,
refusal goes from **36.4% to 48.0%** — 73 laps that previously produced a
number now refuse with a named cause. That is not a comparison against the
9.4% silence figure from 7 September, which was measured on late-race decision
laps; this window deliberately includes the opening third, where refusing is
correct.

**The validation is at Baku itself.** With both checks in, the 2026 race has no
usable fit at all through lap 40 — it stayed on one stint until 39, r above 0.90
the whole way. From lap 41 the field splits, r falls 0.77 → 0.37, and the trend
lands at −0.049 to −0.065 s/lap: **0.035 to 0.047 s/kg**, inside the published
0.030–0.040 band that the model is never told about. The moment the columns
come apart, the number it produces is right. Monte Carlo goes to zero usable in
the window too, and the four laps it used to allow claimed gains of 0.2–0.5
s/lap.

**What it says about the calls already in the ledger.** The Azerbaijan entry
four days ago recorded the first call at lap 11, with no car yet stopped, and
called it "the first race where the decision layer had room to decide". Four of
those fifteen calls — laps 11, 12, 16 and 17 — came from fits this model now
refuses, at r = 0.93 to 0.98. The remaining eleven, laps 41–51, sit exactly in
the stretch where the columns had come apart and the trend was in the fuel band.
So eleven of the fifteen stand and four were made on a fit that could not tell
fuel from tyre wear. They are stamped with the model that made them, which is
what the fingerprint is for; rescoring the race under today's model is the next
obvious use of `scripts/rescore.py`.

**Being clear about what this is.** It is not a capability gain. The engine does
not speak earlier than it did — it speaks *less*, and what it says is no longer
two cancelling halves. Making it speak during a first-stint-only phase needs the
fuel term fixed to the physics prior rather than fitted, so degradation is
identifiable against it instead of trading against it. That is the next job, and
it is a different kind of change: this one removes false confidence, that one
buys back the laps.

**Found on the way out: the README had rotted, and its own tool said so.**
`scripts/readme_examples.py` exists because two blocks drifted on 8 August. Run
today it showed three: the hazard baselines and circuit factors (the history
refit moved them to 106 races), the pooled degradation table (HAR +0.0394 →
+0.0378, 80 of 95 races → 81), and the lap-34 strategy call, which no longer
recommends a stop at all — "now on SOF marginally ahead; no clear call" at
P5.11 where the file claimed "PIT now on HAR" at P4.85. Confirmed against a
worktree at HEAD that today's change did not cause it: the drift came from the
September refits, and nobody had run the check since. The tool worked. Writing
the tool is not the same as running it, which is the same shape of mistake as
writing `MIN_STINTS` and never watching it fire.

`n_stints` is also now labelled *car-stints* on the screen and in the fit
summary, because that is what it counts, and a guard already misread it once.

---

## 2026-09-26 — Baku: a live ledger again, and twenty-three laps of silence

The first live race since Zandvoort on 23 August. Armed at 07:30 after a dry run
that passed, engine up at 11:45:51, clean finish at 15:15: **11 MB and 65,064
lines recorded, 15 calls committed to git as they were made** (12:22, 12:23,
12:30, 12:32 …), no engine relaunches, `commits_failed: 0`. Every row stamped
`source: live`, `unfitted: ""`, `models: ca394ab+dirty` — the `+dirty` is an
uncommitted `.gitignore` line of the user's, left alone, and cannot change engine
behaviour.

**The window check the runbook asks for: passed.** The first published call came
on **lap 11**, well before the lap-26 line, and no car had stopped. Laps 11, 12,
16 and 17 are genuine first-stop timing — pit lap 17, 18, 16, 23 on mediums — not
"stay out" by arithmetic. That is the first race where the decision layer had room
to decide and used it.

**Then nothing from lap 18 to lap 40.** Not throttling, and not the ledger: the
forecast file stops at the same laps, and forecasts need the same pace fit. The
sweep over the recording says why — the fit refused on a **positive race-lap
trend, +0.04 to +0.13 s/lap**, above the 0.035 tolerance set on 8 September, for
twenty-eight consecutive laps.

Laps 31 to 39 report *exactly* +0.0726, to four decimals, nine laps running. An
unchanging fit means no new clean laps arrived at all in that stretch.

*(Corrected after auditing the recording, an hour after this entry first said
neutralisation explained the whole gap.)* The track-status timeline puts the two
safety cars at **laps 31–35 and 36–38**. That matches the frozen fit exactly: the
clean-lap filter drops neutralised laps, the sample stopped growing, and laps after
a restart are slower than the ones before, which is what a positive trend measures.
It explains laps 31 to 39 and nothing else.

**Laps 18 to 30 were green.** Brief yellows at lap 9 and lap 30, nothing more, and
the fit still refused on trends of +0.05 to +0.13 under green running. So there are
two findings here, not one: a neutralisation effect from lap 31, and an unexplained
positive trend through the middle third of a green race. The second is the
interesting one and is not diagnosed. Both are why the pre-race window sweep could
not predict this race - 2025 Baku was usable from lap 20 - but only the first has a
cause attached to it.

From lap 41 it spoke again and stayed decisive: stay out on softs, margins +4.4 to
+4.7. RUS won on a two-stop.

**Scorecard.** The recommendation-only numbers read "worse" — 15 calls all on the
leader, and the hold-position baseline was flawless on him, exactly the degenerate
baseline written up on 26 August. The field forecast is the readable half: 330
claims, **Brier top-3 +36.8%**, points +22.5%, win worse, mean position error 1.83
against 1.50, and reliability bands that track claimed against observed.

---

## 2026-09-15 — The recorder gets back up

Two races have been armed and left, and on neither was anybody there when it went
wrong. So the launcher now relaunches an engine that exits before its deadline.
Before relaunching anything, two questions.

**Does the recording survive a restart?** Yes — the SignalR feed opens it in
append mode.

**Does the ledger?** It did not. The laps already logged were held in two sets in
memory, started empty in every process, and never read back from the file. A
relaunched engine would log every earlier lap again, into the same file — the
session name is the same — and every score computed from it would count those
calls twice. The runbook said "the ledger will not re-log a lap it already
wrote". True inside one process, which is all a reconnection is; false across a
restart, which nothing had ever done. The engine now seeds both sets from the
ledger files, and skips a torn last line rather than failing on it.

**The watchdog.** The one-shot timer is replaced by a deadline and a two-second
poll: an engine found dead is logged, relaunched after 30 seconds, up to ten
times; the deadline stops it. Still one connection at a time — the next engine
starts only once the last has gone. A dry run can make the stub crash, which is
how the relaunch is tested without a real one.

**The give-up test failed first, and it was right to.** It looked like timing —
two one-second crashes, a poll and a backoff in a five-second dry run — and it
was, but underneath was an ordering bug: the loop checked the deadline before it
checked the engine. An engine that died between polls, with the deadline reached
on that same poll, ended as a normal finish and the crash was never logged.
Reordered, and the test now takes a longer dry-run deadline instead of a
one-second margin on a CI runner.

422 tests; the seven launcher tests pass under `/bin/bash` 3.2; a real dry run on
this repository passes with no false relaunch.

---

## 2026-09-14 — Does Baku leave the engine anything to decide?

Monza's calls were all "stay out" because the fit became usable ten laps after
the last lap a stop could pay. Baku's runbook said the window closes around lap
26, but nobody knew when the fit becomes usable there. So I measured it on the
last four Baku races, rebuilt from the archive, before the race rather than after.

**A sweep that reads each recording once.** `fold_to_lap` re-reads the file for
every lap; `scripts/window_sweep.py` reads it once and fits at each lap boundary.
Checked against `fold_to_lap` at Madring laps 12, 13, 16 and 17: identical. It
reports the lap the fit *stays* usable from, because a fit can flicker — Madring
was usable at 12, refused 13–16, usable from 17.

| year | early neutralisation | fit stable from |
|---|---|---|
| 2022 | VSC laps 9–10 | 12 |
| 2023 | SC laps 10–13 | 26 |
| 2024 | none | 24 (usable from 16) |
| 2025 | SC laps 1–4 | 20 |

**Then I wrote the wrong conclusion and caught it.** I turned that into a column
of "laps of real decisions" — 14, 0, 2, 6 — and put it in the runbook. The 2025
backtest disagreed: across laps 20–26 the engine gave 13 to 17 stop calls of 20,
and at lap 20 and again at 26 it called SAI in for lap 26, which is when he
pitted. Those were *first* stops. The lap-26 break-even is for a second stop;
for a car that has not stopped, the stop is mandatory and the engine is choosing
when. The column counted a window that did not apply.

**The case that does close it is a mass stop.** In 2023 the field made its one
stop between laps 4 and 10, around the safety car. At lap 26 the backtest gave
three stop calls of twenty — OCO, HUL and DEV, precisely the three cars that had
not yet stopped — and "stay out" to everyone else. Correct, and not a decision.
The pooled stops are also why the fit refused until lap 25: every car on one stint
and one compound is the rank deficiency from 8 September.

So the Saturday note is not "was there an early safety car" but "did the field
make its stop early", and the runbook now says that.

**The launcher's CI job is real.** Its first run on GitHub's macOS runner:
5 passed, 0 skipped — the runner's `/bin/bash` is 3.2, so the test that puts the
Spanish GP's line back and requires the dry run to fail actually ran.

---

## 2026-09-13 (evening) — A launcher that gets run before it is trusted

The Spanish GP died on one line that every check had walked past. So the rule
for the launcher now is the rule the rest of this project learned the hard way:
check the claim by running the thing, not by reading it.

**`race_day.sh --dry-run`** runs the whole script now — real preflight, real
`caffeinate`, real trap handling — with a stub in place of the engine executable
and nothing else changed. The launch line and its array expansion run exactly as
on race day. The verdict is whether the stub was actually reached, and the
dry-run log is truncated first, because a success line left by an earlier run
would otherwise pass a launch that failed.

**`tests/test_race_day.py`** runs it inside a throwaway git repository under
`/bin/bash`, and CI gains a **macOS job** for it: Linux's bash 5 accepts the
construct that failed, so a Linux run would pass whether or not the bug was
there. The test that matters puts the old line back and requires the dry run to
say FAILED. Checked on this Mac, bash 3.2.57: passes with the fix, fails without
it.

My first version of the guard test failed against the correct script. It asserted
the broken form `"${REHEARSE_FLAG[@]}"` was absent, and the broken form is a
substring of the fix. A check written to catch a silent pass, caught instead by
failing loudly for the wrong reason — the better way round, but the same lesson.

A real dry run on this repository with Baku's arguments: `dry run OK - the launch
line ran under bash 3.2.57`.

**History refit through Madrid.** Every season preserved (checked against a
backup taken first); 106, 106 and 97 races. Baku moved slightly: degradation
factor 0.908 → 0.921, second-stop break-even 24 → 25 laps.

**And the alias gap, again.** Madrid's race was filed as `Madrid` in the
safety-car history and queried as `Madring` by the feed, so a circuit with a race
of history still read as having none there — the 22 August bug on a new circuit.
`circuit_aliases.py` says to re-run it whenever a season is added, and nobody had
for 2026's new track. F1's session info confirms the pair; with `Madring →
Madrid` added it resolves for safety car, attrition and pit loss. Degradation
still declines on a single race whose scale did not come out usable, which is the
fit refusing, not the lookup missing.

**The runbook is retargeted at Baku**: Saturday 26 September at 12:00 Irish, so
armed Friday night, after a dry run that must say OK. The window is tight — last
useful second stop about lap 26 of 51, against a first usable fit at lap 17 at
Madring and lap 32 at Monza.

---

## 2026-09-13 — The Spanish GP, recorded by nobody

Armed unattended at 08:08, verified detached and awake, and dead at 13:45:23:

    ./scripts/race_day.sh: line 140: REHEARSE_FLAG[@]: unbound variable

macOS runs the script under `/bin/bash` 3.2, where expanding an *empty* array under
`set -u` is an error. On a real race that array is always empty. It came in with
`--rehearse` on 29 August, and the one path that would have exercised it was a
live race — Monza went unrecorded and no rehearsal ever ran, so it waited for
today. The engine launch aborted in its own subshell, the script logged "no ledger
written" and exited, and the 14:13 health check found nothing running. **Zero live
calls.** Fixed in `47722b9` and verified under bash 3.2 for both the empty and
`--rehearse` cases; not restarted, because the check was written to report rather
than open a feed connection unsupervised.

Every guard in `race_day.sh` checks something before the wait — branch, identity,
port. None checks that the launch line itself parses under the shell that will run
it, and that is the one thing that failed.

**What the race was, from the archive.** 57 laps at Madring. ANT won from VER and
NOR, all three stopping once on lap 13–14 and running 43 laps on hards; RUS
two-stopped to P5; PIA, LAW and LEC ran long and stopped on laps 41–47.

**Backtest, rebuilt from the archive** (`backtest of 2026-r14-archive.txt`, all
four models `unfitted`, 176 calls across 22 cars at laps 20–55):

| | |
|---|---|
| first usable fit | **lap 17** (lap 16 refused on trend) |
| window line | 57 − 22 = lap 35 |
| stop calls per lap, 20→55 | 12, 11, 14, 8, 6, 6, 2, 2 |
| Brier top-3 skill | +73.4% |
| mean position error | 1.02 vs 1.16 baseline |

Unlike Monza, the window was open: the engine could speak from lap 17 and a stop
could still pay until 35, and the stop calls thin out after 35 as the arithmetic
says they should. That is the first race where the decision layer had room to
decide, and it did so running blind on field averages.

None of it is evidence. The rows were made against a file containing the result,
they cover all 22 cars rather than the leader, and the calibration bands between
20% and 80% hold six or seven forecasts each, which is too few to read. What it
shows is that the engine *would* have produced usable calls at a circuit it had
never seen — the claim the live run was meant to prove, and did not.

---

## 2026-09-11 — Madring, and a tool only ever tested on the wrong kind of session

FP1 and FP2 went by unrecorded again. The reason for recording FP2 was the tyre
data, though, and once a session is over the archive has it, so both were rebuilt
with `fetch_recording.py --session`: 20,274 and 17,085 events. Two things came out
before any modelling happened.

**The feed calls the circuit `Madring`.** The schedule says Madrid, every
document here says Madrid, and the dashboard on Sunday will say Madring. It
resolves as unknown in all four models either way — checked, not assumed — but a
runbook that tells you to expect a name the screen never shows is a runbook that
produces a scare at 14:05.

**The practice tool produced nothing, and it had said it would.** Both fits
refused:

| | FP1 | FP2 |
|---|---|---|
| race-lap trend | +0.71 s/lap | +1.54 s/lap |
| residual std | 10.2 s | 6.4 s |
| r² | 0.21 | 0.37 |
| laps excluded as implausible | 174 | 146 |

Every degradation came out strongly negative. The guards did exactly their job.

The fault is the premise. The decomposition reads race lap as a proxy for fuel
burn, which is true in a race and false in practice: fuel is reset between runs,
and a low-fuel qualifying simulation sits between two high-fuel long runs, so lap
number carries no fuel information at all. On 7 September I wrote into that
script's docstring that its number "reads low" and should be treated "as a lower
bound". I had run it once, against the Hungary *race* recording, where the
premise holds. It had never met the only kind of session it exists for. That is
the same shape as every claim this logbook has had to walk back — written with
confidence, checked against the wrong case.

**What would work, and why it is not being built tonight.** Fuel-corrected
long-run analysis, the way teams read practice: long runs only, each lap corrected
by the physics fuel prior for laps into the stint, a separate intercept per stint,
per-compound slope fitted within stints, no race-lap term. That is a real
estimator and it is two evenings, not one. And the corpus answered on 7 September
how much it would buy Sunday: a 40% change in a circuit's degradation factor moved
2% of decisions. A perfect Madring factor would barely touch the calls. It is
written down as the right next step for new circuits rather than rushed.

**Also checked tonight, since three `pace.py` changes had landed since the last
full run.** The engine runs end to end: Monza lap 29 — refused before this week —
now produces calls stamped with a clean commit. And the whole fit-and-simulate path
runs at a circuit with no history, producing a call and an `unfitted` stamp naming
all four models, with no path that assumes a fitted track. The runbook, though,
still gave Monza's date in its race command; the Sunday reminder had the right one
and the document did not. Fixed.

So Madring runs blind on all four models, says so in every row, and the only open
question on the day is the one Monza raised: whether the first usable call arrives
before the break-even lap.

---

## 2026-09-08 (evening) — One lap, and a column that was three times another

Silverstone lap 28 was the last rank deficiency, and guessing was not going to
find it — so I rebuilt the design matrix and took its null vector. That names the
collinear columns rather than describing them.

    offset:SOF   -0.9487
    age:SOF      +0.3162

A ratio of exactly one third. **There was one soft lap in the race, run at tyre
age 3**, so the soft's age column was three times its offset column, everywhere,
exactly. Rank 29 of 30.

One observation determines a level *or* a trend, never both. The fit had been
asking for an intercept and a slope from a single point, and being refused for
the rest of the race on the strength of it.

**The same shape as this morning's Monza bug, a different mechanism.**

| | collinear with | because |
|---|---|---|
| Monza | compound offset ↔ **driver dummies** | nobody who ran that compound ran another |
| Silverstone | compound offset ↔ **its own age column** | one lap cannot fit an intercept and a slope |

Both are rank conditions rather than quality thresholds, which is worth saying
plainly: below the limit the parameter does not exist, as against being estimated
badly. So `MIN_AGES_FOR_SLOPE = 2` is arithmetic, not a number chosen to make a
race pass — two points determine a line.

**Where the number comes from instead.** The compound still needs a degradation
rate or the simulation has nothing for that tyre, so it takes the pooled prior's,
which is the whole of what is known about it. Checked rather than assumed: at
lap 28 the soft comes out at **0.0645** against a prior of 0.0646 × 0.999 = 0.0645
— the blend handed it over verbatim, because the compound is passed to it with a
lap count of zero. By laps 36 and 44 there is real soft running and it fits its
own rate again, 0.0745 and 0.0675. And it warns, so a prior-derived number is
never mistaken for a measurement.

**Silence across the corpus, over two days:**

| | usable | silent |
|---|---|---|
| 7 September | 23 / 32 | 28% |
| + trend tolerance | 25 / 32 | 22% |
| + offset identifiability | 28 / 32 | 12.5% |
| + this | **29 / 32** | **9.4%** |

The three that remain are all the same refusal and it looks right: Suzuka lap 21
at +0.2985 s/lap, Monaco 31 and 42 at +0.1644 and +0.0546. Genuinely positive
trends rather than noise around zero, at points early enough that the
decomposition has not settled.

**What the two days actually found.** Not one bug but a family: three separate
places where the fit was asked a question the data could not answer, and answered
anyway — the minimum-norm solution obliging with an arbitrary split — after which
a guard downstream caught the resulting nonsense and refused. Every one of those
guards was working. Each refusal was correct. And each of them hid its own cause,
because a refusal is where an investigation stops.

---

## 2026-09-08 (later) — The spread was the symptom, and the guard hid the cause

Two guesses at the Monza silence, both wrong, before the actual answer.

The refusal was a **61-second driver pace spread** on a circuit whose lap is 84
seconds. First guess: cars with too few clean laps getting wild intercepts, since
Monza was red-flagged on lap 2. Checked it — driver 11 had **ten** clean laps and
fitted at 29.99 against a field at 88. Not thin data.

Second look: the spread warning never appears alone. It comes with *"effects are
not separately identified"*, every time. When the design matrix is rank
deficient, `lstsq` returns the minimum-norm solution, and the minimum-norm
solution splits pace arbitrarily between driver intercepts and compound offsets.
Some drivers at 88, some at 30. **The spread was not a second cause; it was the
first one's symptom, and refusing on the symptom is why the cause sat there
unexamined.**

**Then the dependency, which is exact.** At lap 29, nineteen of twenty drivers
had run a single compound. Two of them had run only the soft — so the soft-offset
column *is* the sum of those two drivers' dummies. Perfect collinearity, rank 27
of 28, one dependency, and it matches. You cannot tell "the soft is slow" from
"these two drivers are slow" when they have never run anything else.

That is not an edge case mid-race. It is the normal state of a first stint.

**The fix is to stop asking the question the data cannot answer.** A compound's
offset is identifiable only if somebody who ran it also ran something else. Where
nobody did, the offset column comes out and the effect folds into those drivers'
intercepts — which is exactly what the evidence supports. The age terms are
untouched: degradation is a within-stint slope, orthogonal to both. And it says
so in a warning, because those drivers now look faster or slower than they are.

| | before | after |
|---|---|---|
| Monza lap 21 | 60.7s spread, refused | **4.6s, usable** |
| Monza lap 29 | 61.7s spread, refused | **3.9s, usable** |
| Hungary lap 12 | 44.3s, refused | 4.3s, still refused (trend +0.1355) |
| Hungary lap 16 | 67.2s, refused | 47.4s, **still refused** |
| Silverstone lap 28 | refused | still refused (other dependency) |

Hungary lap 16 is the case the guard's own docstring was written for, and it
still refuses: it has two unbridged offsets and *remains* rank deficient after
both come out, so something else is degenerate there too. The safety property
holds.

**Silence across the corpus, over the day:**

| | usable | silent |
|---|---|---|
| yesterday | 23 / 32 | 28% |
| after the trend tolerance | 25 / 32 | 22% |
| after this | **28 / 32** | **12.5%** |

What Monza says now is worth having: spread 4.6s and 3.9s, trend negative, r² 0.93
to 0.97, everyone staying out with margins of 0.5 to 2.8 — which at lap 21 of 53
on seventeen-lap-old tyres is right.

**Noticed and not acted on:** Monza lap 29 fits a race-lap trend of −0.35 s/lap,
roughly eight times the fuel prior. The guard only tests the positive side, so
nothing objects. An implausibly *negative* trend is as much a sign of a confused
decomposition as a positive one, and there is no evidence yet about which races
it would catch — so it is written down rather than fixed on a hunch.

---

## 2026-09-08 — A sign test with no tolerance, and a race of silence

Yesterday's corpus turned up something bigger than the question it was asked:
nine of 32 decision points had no usable pace fit, and four of those were Monaco
— every lap sampled, 31, 42, 54 and 66 of 78. The engine was silent for an entire
Grand Prix.

**The reason at Monaco was one guard, and it had no tolerance.**

    if self.race_lap_coef > 0:
        reasons.append("race-lap trend is positive; cars get faster as fuel burns off")

The physics is right: fuel burns off and the track rubbers in, so the trend
should be negative. But a strict sign test refuses at zero. Monaco lap 54 came
back at **+0.0044 s/lap** — 0.3 seconds across a 78-lap race, indistinguishable
from nothing — and that threw away a fit built on **739 clean laps**.

A coefficient near zero is uninformative, not wrong. What is wrong is a trend
positive by more than the fuel effect that should dominate it, so that is the
tolerance now: ~0.035 s/lap, the fuel model's own magnitude at a long race
length. Physics-scaled rather than a constant chosen to make Monaco pass.

**What the guard was built for, checked rather than assumed.** The docstring
cites Hungary lap 16 — a 67-second spread in driver pace and +28 s/lap of hard
degradation. All six known degenerate fits still refuse:

| | trend | spread | |
|---|---|---|---|
| Hungary lap 12 | +0.1355 | 44.3s | refused |
| Hungary lap 16 | +0.0335 | 67.2s | refused |
| Hungary lap 20 | +0.0432 | **4.2s** | refused |
| Monza lap 15 | +6.2136 | 75.6s | refused |
| Monza lap 21 | −0.0726 | 60.7s | refused |
| Monza lap 29 | −0.3500 | 61.7s | refused |

Hungary lap 20 is the one that matters: its spread is 4.2s, so the pace-spread
guard does not catch it and the trend test is doing sole work. At +0.0432 it
stays refused, by a margin of 0.008 s/lap. That is uncomfortably close, and it is
the honest position — the two cases genuinely sit that near each other, and a
threshold pretending otherwise would be a threshold chosen for comfort.

**Corpus-wide: 23 of 32 usable becomes 25 of 32.** The two recovered are exactly
Monaco 54 and 66. Nothing else moved in either direction, which is the shape a
targeted fix should have. Monaco 31 and 42 stay refused at +0.11 and +0.055 —
genuinely positive, not noise.

**And what it now says at Monaco is sensible**, which had to be checked, because
a guard that makes the engine speak is only an improvement if the speech is worth
having. Lap 54: leaders stay out on hards, expected positions tracking the actual
order, one marginal pit call flagged at margin +0.02. Lap 66: everyone stays out
with margins of 1.8 to 3.0, twelve laps from the flag. Degradation 0.024–0.028
s/lap, which is Monaco.

**The remaining seven silences are not this problem.** Two are a 60-second driver
pace spread at Monza, three are rank deficiency, two are Monaco's genuinely
positive trend.

*(Corrected later the same day: the pace spread and the rank deficiency are not
different causes. The spread is the rank deficiency's symptom, and the guess in
the original sentence — that cars with too few clean laps get wild intercepts —
was wrong. See the next entry.)*

Silence went from 28% of sampled race distance to 22%. That is progress and not
a solution, and the largest remaining block has a different explanation.

---

## 2026-09-07 (evening) — Asking the corpus, and a control that made it a result

Three races failed to answer whether the 28 August degradation refit changes any
decisions. Zandvoort could not separate the priors, Monza could not speak until
after its window shut, and Madrid may do the same. So: ask the archive instead.

Eight circuits chosen to span the change, both priors run against the same folded
state, one fold per lap:

| round | circuit | Δ factor | changed |
|---|---|---|---|
| 7 | Barcelona | **−0.815** | 0 / 16 |
| 12 | Zandvoort | **+0.541** | 1 / 16 |
| 6 | Monaco | +0.403 | *unusable at all four laps* |
| 5 | Montréal | +0.304 | 1 / 16 |
| 3 | Suzuka | −0.304 | 0 / 12 |
| 10 | Spa | −0.249 | 0 / 12 |
| 13 | Monza | −0.100 | 0 / 8 |
| 9 | Silverstone | −0.034 | 0 / 12 |

**2 of 92 calls changed — 2.2%.** Barcelona is the one that says it loudest: the
largest factor move in the set, 2.19x to 1.38x, and not one decision moved.

**The control is what makes that a finding rather than an absence.** "No change"
and "no measurement" read identically, and I have been caught by exactly that
shape three times this week. So: the current prior against *itself* with
degradation tripled — **6 of 16 changed, 38%**, including stay-to-pit flips and
compound swaps. The harness sees change when there is change. It is now a
`--control` flag rather than a script I ran once, because a comparison tool
without a sensitivity check invites the misreading.

**What it means.** The refit corrected a real and demonstrable error — a pooled
soft tyre that improved with age, one race in five contributing a negative scale
— and it barely touches the calls. A 40% shift in the circuit factor moves 2% of
decisions; a 200% shift moves 38%. Most pit decisions are not close: the margin
between the best option and the next one is usually large against anything the
degradation prior does at realistic magnitudes.

That is worth knowing and slightly deflating. Four days of model work, correct
work, with almost no effect on the output the project exists to produce. The
honest version for anyone reading the repository is that the model is *more
right* and the engine is *barely different*, and both halves belong in the
sentence.

**The finding I did not go looking for.** Nine of 32 decision points were
unusable because the pace fit never identified — and four of those nine are
Monaco, at every lap sampled: 31, 42, 54, 66 of 78. Monza was unusable at two of
four. The window problem found on 6 September is not a Monza quirk; it is a
pattern at low-degradation processional circuits, where the engine may have
nothing to say for most of the race whatever prior is loaded.

That is a bigger lever on decision quality than any prior. A better model that
cannot speak is worth less than a worse one that can, and 28% of the sampled race
was silence.

---

## 2026-09-07 (later still) — Stamping which model made the call

The 27-of-28 scare earlier today was a comparison against a file written five
weeks and four model changes ago. `source` said where the data came from and
nothing said which model produced it, so nothing could have warned me.

`models` now goes on every Prediction and Forecast: `<commit>/<params hash>`.
The hash covers what actually reaches a decision — the pooled degradation shape,
the four per-circuit factors *for the circuit being raced*, the pit-loss baseline
and its botched-stop tail, each model's race count. The circuit is in it
deliberately: the same code and the same files are still a different model at a
different track, and a fingerprint that ignored that would call two incomparable
rows comparable.

A dirty tree stamps `+dirty` rather than a commit it is not, and a missing model
contributes the literal `none` rather than being skipped — "no pit-loss model"
and "a pit-loss model hashing to nothing" must not be the same value.

**Two things went wrong while building it, both the house speciality.**

*The field was empty exactly where it mattered.* I wired the fingerprint into the
engine, the tests passed, and a real backtest wrote `models=`. The engine is one
of two paths that build predictions; `backtest` builds them directly and had no
stamp — and a backtest is the file most likely to be compared against another one
months later. The `unfitted` field added this morning had the same hole for the
same reason, silently, since I wrote it. Both now come from one shared function
instead of a method the other caller cannot reach.

*The banner did not fire on the case it was built for.* I excluded unstamped rows
before counting distinct versions, reasoning that absent is not the same as
different. It is not — but it means a file mixing old unstamped rows with new
stamped ones counts as **one** model, and that is precisely the Hungary file. The
tidy principle produced a check that was silent on its own motivating example. An
unstamped row is now its own version; a file that is wholly unstamped still says
nothing and is not flagged.

`race_report` refuses to average across versions and says which it found. Only
caught because I ran it against the real Hungary file rather than a fixture built
to agree with me.

---

## 2026-09-07 (later) — Checking the archive against a race I did record

`fetch_recording.py` rebuilt Monza from F1's archive and the backtest off it
produced a real finding. But the tool had never been checked against a race where
the answer is already known, so that finding rested on an assumption: that a
reconstruction folds to the same race as the capture it replaces.

Zandvoort and Hungary were both recorded live. Fetching them from the archive
gives two cases with ground truth.

**Folded state, archive against capture:**

| | Zandvoort | Hungary |
|---|---|---|
| circuit, lap count, track status | identical | identical |
| final classification, all 22 cars | **identical** | **identical** |
| events | 77,228 vs 79,761 | 74,300 vs 76,979 |

The 3% event gap is the initial snapshot frame, keepalives, and the telemetry
topics the fetch deliberately skips. None of it reaches race state, which is why
the classifications match exactly.

**Then the check that actually matters — the calls.** One backtest from the live
capture and one from the archive, same laps, same drivers, same models:

| | matched calls | differing |
|---|---|---|
| Zandvoort | 24 | **0** |
| Hungary | 28 | **0** |

**52 of 52 identical.** Same stop-or-stay, same target lap, same compound.
Expected positions differ by at most 0.02 places, mean 0.004 — Monte Carlo noise
across 1,500 simulations, not a difference in the data.

**The first Hungary comparison I ran said 27 of 28 differed, and it was my
control that was wrong.** I compared the archive backtest against
`predictions/2026-hungarian-gp.jsonl`, which was generated on 3 August — before
the stay-out option, before per-circuit pit loss, before the degradation rebuild,
and before the alias fix that made `Hungaroring` resolve to Budapest at all. It
has no `stop` field, so my comparison defaulted all 28 rows to "pit" and could
not have matched a model that can now say "stay out". Every one of those 27
differences was five weeks of model change wearing the costume of a data problem.

Had I stopped there I would have reported the archive as unreliable, and the fix
would have been to a tool that was working. The tell was that the number was too
large: a data-fidelity fault does not flip 96% of calls, it perturbs a few.

That file is still in the repository and will mislead the next comparison the
same way. It is stamped `backtest of ...` so it cannot pass as live, but nothing
in it records *which model* produced it, and provenance that stops at the data is
only half of it.

**What this licenses, and what it does not.** It licenses the Monza backtest and
every archive race after it: the reconstruction is not an approximation of the
capture, it is the same race arriving by a different route. It does not license
calling any of them evidence — the file contains the result, `backtest` stamps
every row `backtest of <file>`, and the ledger still refuses to commit from a
replay. A rebuilt race can tell you what the model would have said. Only a live
ledger can tell you it said it first.

Worth noting the order I did this in was wrong. I committed the Monza finding
first and validated the tool that produced it afterwards, which is the same
mistake as trusting a number because it looked reasonable. It happened to hold.

---

## 2026-09-07 — Monza, rebuilt from the archive, and a window that had already shut

The race went unrecorded. The live ledger is gone and cannot be recovered — a
commit timestamp proving a call preceded the outcome is not something you can
make afterwards. The *data* turned out not to be gone at all.

**F1 keeps the streams.** The archive at `livetiming.formula1.com/static/` holds
the same per-topic streams the socket pushed, FastF1 already fetches them, and
`replay.py` has always read FastF1's `[topic, data, timestamp]` line format
alongside the raw frames. That second reader had existed for months and had never
been pointed at the archive. `scripts/fetch_recording.py` joins the three:
56,424 events, 7.6 MB, folding to `Race @ Monza lap 53/53` with every car's
compound, age and stop count. Smaller than a live capture because `Position.z`
and `CarData.z` are skipped — compressed telemetry the reducer never reads.

The wider effect is worth more than Monza. Backtests were limited to the two
races I happened to record. Every race in the archive is now available.

**Then the backtest, which found something I would not have guessed.**

Nine laps requested, 16 through 48. The first four were refused:

    lap 16: effects are not separately identified
            race-lap trend is positive (+6.23 s/lap)
            driver pace spread of 75.7s is not physical
    lap 20: ... HAR degradation of -1.66 s/lap is out of range
    lap 24: driver pace spread of 61.4s is not physical
    lap 28: driver pace spread of 61.7s is not physical
    lap 32: 187 clean laps known, logged predictions

The fit does not become identifiable at Monza until **lap 32**. And Monza's
break-even — written into `RACE_DAY.md` three days before the race — says the
last lap on which a stop can pay for itself is **lap 22**.

| | Monza | Zandvoort |
|---|---|---|
| race laps | 53 | 72 |
| last lap a stop wins | **22** | 50 |
| first usable call | **32** | 21 |
| overlap | **none** | 29 laps |

**The decision window shuts ten laps before the engine can speak.** All 110 calls
are "stay out", and not one of them is a decision: there was no lap on which the
engine was both able to answer and able to answer anything else. The six
exceptions are LEC, running P22 a lap down after a lap-1 stop, and PER in P18 —
cars where a stop is nearly free because there is nothing to lose.

This is not the degradation model being wrong. Every component behaves as
documented: the pace fit refuses rather than publishing a degenerate answer,
which is the feature, and the break-even is honest arithmetic on a circuit with
the 4th-highest pit loss and a low degradation factor. It is the *interaction*
that is empty, and neither component can see it.

**Why Monza and not Zandvoort.** High pit loss and low degradation make the
viable window short; a red flag on lap 2 and the neutralised running after it
make the fit slow to identify. Zandvoort has the opposite of both, and its window
is 29 laps wide — which is why the stay-out rescore there had two genuine "pit"
calls at laps 21 and 25 and Monza has none.

**What this answers.** On 4 September I wrote that the 28 August degradation
refit changed zero decisions at Zandvoort, and that "Monza is the first race that
can actually test it." It cannot. At Monza the engine could not have recommended
a stop under either prior, because it has nothing to say until after the only
window in which stopping wins. The test is still outstanding.

**The diagnostic I did not have.** Break-even is computable before a race; the
first usable lap is not, but the dashboard shows it live. If the first call
arrives after the break-even lap, every call that follows is forced, and the
race should be read that way rather than as a series of judgements. That check is
now in `RACE_DAY.md`, because Madrid on Sunday is a new circuit where the fit may
well be slow and nobody will otherwise notice.

---

## 2026-09-05 — A sentence I kept repeating, and the repository that disproved it

No rehearsal happened. FP1, FP2, FP3 and qualifying all went by; the race is in
fifteen hours. Sat down to write that up honestly and found the more interesting
problem underneath it.

**For eight days I have been calling the rehearsal urgent because "the live path
has still never run against a real green-flag session." It is not true, and the
evidence against it is in this repository.** The Dutch GP ran live on 23 August:
49 calls committed to git lap by lap between 15:00 and 16:07 while the race was
running, a 13.7 MB recording, every row stamped `source: "live"`. `git log
predictions/2026-dutch-gp.jsonl` shows the timestamps. I have quoted that same
race as the project's headline achievement in the README while simultaneously
describing the path that produced it as never having run.

The sentence came from the note written the night *before* Zandvoort, where it
was true. It went into `RACE_DAY.md` on 28 August, survived every subsequent
edit of that document, and I repeated it out loud several times as "the oldest
open risk in this project" — including yesterday, while looking at the ledger
that refutes it.

**What it cost:** it inflated the stated risk of going in without a rehearsal.
The real exposure is narrower and I should have been describing that instead.

| change | landed | run live? |
|---|---|---|
| `source` stamping on ledger rows | 28 Aug | no |
| degradation refit | 28 Aug | no |
| `--rehearse` / `ledger_mode` | 29 Aug | no |
| `model.prior` on the dashboard | 28 Aug | no |

Five commits since the last live race, none of them feed-layer, and **all four of
those changes were exercised end to end on a 60x replay yesterday** — ledger
writing, forecasts writing, `model.prior` reading `1.046x / 3 races / 80 pooled`.
The things a replay genuinely cannot test, the endpoint handshake and folding
live frames, are precisely the things that have not been touched since they last
worked through a full Grand Prix. The endpoint itself was re-checked yesterday
and still accepts unauthenticated connections.

So the honest position going into Monza is: the engine has completed a live race,
the changes since are replay-verified, and the rehearsal would have been a
belt-and-braces check rather than a first flight. Missing it is a real gap and a
smaller one than I said.

**The pattern, and it is getting tiresome in a useful way.** Every finding in
this logbook since 22 August has been a claim that could not survive being
checked against the thing it described: a `.get` with a plausible default, a
README feature nothing implemented, a guard reading the wrong aggregation level,
a test that could not fail. This one is the same shape with no code in it at all
— a sentence in a document, true when written, false a day later, and repeated
for eight days because re-reading it felt like knowing it. The defence that works
is the same one: check the claim against the artifact, not against memory.

`RACE_DAY.md` now carries the correction rather than the claim, since it is the
document I will be reading at 13:45 tomorrow.

---

## 2026-09-04 — The refit changed the model and not one call

Two days before Monza, and the question I had not asked about the 28 August
degradation rebuild: **did it change any decisions?** It moved Zandvoort's factor
from 0.505x to 1.05x, corrected a pooled shape that had the soft tyre improving
with age, and took the break-even for a second stop from 47 laps to 22. All of
that is defensible on its own terms. None of it is evidence that the engine would
have *called* anything differently.

The answer is no. Matched lap-for-lap and car-for-car against the previous
rescore — same 48 laps, same cars, one model changed — the old and new priors
produce **zero different decisions**. Not close: identical, 48 of 48, still 47
stay-outs.

| | old prior | new prior |
|---|---|---|
| Brier (top 3) | 0.0846 | **0.0607** |
| skill vs baseline | +42.0% | **+58.4%** |
| mean position error | **0.50** | 0.58 |
| decisions differing | — | **0 of 48** |

The Brier gain is real and it is a *forecast* improvement, not a decision one:
the same calls, carrying better-calibrated probabilities about where the car
finishes. Position error moves the other way. Had I quoted "+58.4%" without
checking the decisions, it would have read as the strategy improving, and the
strategy did not move at all.

Zandvoort sits in a regime where staying out wins under both versions, so this
race cannot separate them. **Monza is the first race that can.** Its break-even
is 31 laps of 53, so the last lap on which a second stop can be recommended is
lap 22 — a boundary the old prior would have put somewhere else, and one that
falls inside the race rather than past the flag.

**The tool is the other half of this.** The 23 August rescore was done by hand,
which is exactly why its numbers went stale six days later when the model changed
underneath them and nobody noticed. `scripts/rescore.py` now does it as a
command: read a live ledger, re-fold to each of its laps, evaluate the same car
with the current models, score both against the actual classification. Every row
it writes is stamped `rescore of <recording>` so the report refuses to read it as
a live ledger, and the live log is opened read-only.

**Also today, checks rather than changes**, since five commits had landed since
anything ran end to end:

- The full chain works: replayed Zandvoort at 60x, ledger writing, forecasts
  writing, `model.prior` reading `1.046x / 3 races / 80 pooled` on the dashboard.
- A first attempt at that smoke test **passed while running nothing** — `timeout`
  does not exist on macOS, the command failed instantly, and the harness reported
  success. The same shape as everything else in this logbook, this time in my own
  verification rather than in the code.
- F1's endpoint still accepts unauthenticated connections. Last checked 22 August.
- All three `race_day.sh` pre-flight guards fire: usage, port-in-use *before* the
  wait, git identity on a branch.
- Every number in the Monza runbook matches the fitted models exactly.

**What did not happen: the rehearsal.** FP1 and FP2 were today, at 11:30 and
15:00 Irish, and both went by unused. The live path has still never run against a
real green-flag session — the oldest open risk in this project, now thirteen days
old. FP3 tomorrow at 11:30 is the last window that leaves room to fix what it
finds; qualifying at 15:00 is the fallback and leaves none. The runbook has been
retargeted at FP3, since it still pointed at a session that had already gone.

---

## 2026-08-29 — The rehearsal that would have rehearsed nothing

Yesterday's runbook told Friday-me to rehearse the whole chain on Monza FP2, and
listed what it would prove: "the feed connects, the reducer folds a live
green-flag session, the pace fit becomes usable, and **the ledger writes**".

The last one is false, and the reason was already written down in the engine's
own docstring: *"`total_laps` is set by the `LapCount` topic, which practice and
qualifying never send, so a dashboard left running through FP1 records nothing."*
There is a second guard on `session_type` behind it. Run as documented, the
rehearsal would have exercised the feed and the reducer and proved **nothing
whatever** about the ledger, which was the entire reason for rehearsing.

*(Corrected 5 September: this entry went on to call the ledger "the single part
of this system that has never run against a live session." That was false when
written — the Dutch GP ran live on 23 August and committed 49 calls during the
race. See the 5 September entry.)*

I wrote that claim yesterday, in the same session where I found three other
things of exactly this shape. Writing a confident sentence about what a thing
tests is not the same as checking.

**`--rehearse` lifts both guards, and pays for it.** The mode forces two
properties that cannot be switched off from the command line: it never commits,
and it stamps `source: "rehearsal of ..."` on every row. The decision lives in
one function, `ledger_mode`, so the property that matters is directly testable —
`--rehearse --no-commit` and `--rehearse` alone must both come back
`(commit=False, "rehearsal of ...")`, and the test asserts it for both.

**One thing the guard was hiding.** With `total_laps` at zero the simulation runs
against `current lap + 20`, an invented horizon that already existed for the
on-screen recommendation. The logging path took `state.total_laps` directly, so
a rehearsal row would have recorded `total_laps: 0` and, through
`min(lap + horizon, total_laps)`, a **`horizon_lap` of 0** — a claim settled
before it was made. The effective horizon is now threaded through both the
recommendation and the forecast, so the file records what the simulation actually
ran against.

**And a real bug, found by reading rather than by failing.** Yesterday's
provenance commit introduced a second variable called `source` inside the
dashboard command, shadowing the one that holds the feed description. The startup
banner is how race morning confirms it is on the live feed and not a replay, and
on a live run with `--log-predictions` it had started announcing
`pitwall dashboard - live` instead of `- F1 live timing`. Renamed to
`provenance`. While in there: `at {speed or 'max'}x` rendered a max-speed replay
as `at maxx`.

**What I could not test, and am not pretending otherwise.** The guard-lifting is
unit-tested both ways, and the CLI wiring has a test that fails if the flag stops
reaching the `Engine` — I checked that by deleting the line rather than assuming.
But the only non-race recordings in `data/raw/` are single-frame snapshots with
no lap stream, so there is no way to drive the full path end to end until Friday.
That is not a gap in the work; it is the thing the rehearsal exists to find out,
and it is now capable of finding it out.

Also allowed `--rehearse` with `--replay`, which I had initially forbidden on
tidiness grounds. Combining them is how you smoke-test the mode against a
practice recording, and it is strictly safer than the `--replay --no-commit` it
replaces, since rehearsal forces the no-commit rather than trusting a flag.

---

## 2026-08-28 — One race in five was not a tyre, and it had a vote

Set out to check a single suspicious number: Zandvoort's degradation factor of
**0.505x**, second-lowest of twenty-two, sitting between Montréal and Jeddah.
Zandvoort is a banked, high-load circuit and does not belong in that company. It
was also the number that made the 23 August problem unfixable — at 0.505x a
second stop needed **47 laps of running to pay for itself**, so past lap 25 of 72
the engine had no arithmetic under which stopping won, and the cliff term and the
95-race pooling had both failed to move it.

**The factor breaks down by compound, and that is where it was.**

| | overall | HAR | MED | SOF |
|---|---|---|---|---|
| Zandvoort | 0.207 raw | **0.920** | **1.296** | **−1.479** |

Hard and medium were fine — near or above the field average, exactly what the
circuit should look like. The soft said the tyre gets *faster* with age, and it
outweighed them. There is a guard for precisely this, and it did not fire,
because it tests the **aggregate**: +0.207 is positive, so nothing looked wrong.
A guard that checks the sum cannot see a sign error in a term.

Per season it is narrower still. 2022 1.76, 2024 1.27, 2025 0.65, 2026 0.72 —
and **2023 at −1.98**. One race.

**Then the hypothesis I had was wrong, and the data said so plainly.** 2023 was
the wet Dutch GP, so I wrote down "wet races poison the decomposition" and went
to check the other seventeen negative-scale races in the pool. Only five had
meaningful wet running. **Eleven were bone dry.**

What actually separates them is disruption. Against the 78 races with a positive
scale, the 17 negatives were **six times as likely to be red-flagged** (29%
against 5%), had **three times the safety-car starts** (1.41 against 0.47) and
ran **twice the share of the race neutralised** (17.6% against 7.9%). The
mechanism is in the decomposition itself: it subtracts one straight line in race
lap — fuel burn and track evolution together — before anything is attributed to
tyre age. A red flag resets fuel load and track state mid-race. A drying track
falls several seconds a lap. Neither is a straight line, and whatever the line
fails to fit gets attributed to the tyre.

**Two changes, and one test that was tried and rejected.**

The scale is now fitted **per race and combined by median**, not pooled into one
least-squares over every bucket row at a circuit. The pooled form gave a single
failed race a vote proportional to its lap count; a median across three to five
races does not care. And disrupted races — red-flagged, or over 5% of laps on
wet tyres — are excluded from the fit, on a criterion **measured independently of
the answer**. Excluding on the sign of the estimate, which is what I prototyped
first and it looked lovely, systematically overstates every circuit whose true
degradation is near zero: noise there lands either side and only one side gets
kept. Those are exactly the circuits this scale matters most for.

I also tried excluding races above a 20% neutralised share, which is what the
evidence above seems to ask for. **It did not earn its place** — twelve more
races dropped, the fitted shape moved by under 0.002 s/lap on every compound,
Silverstone went from two usable races to one, and Zandvoort's factor moved
1.046 to 1.026. The correlation is real and not independent: a race neutralised
that heavily is usually already red-flagged or wet. Removed.

**What it did to the model.** 80 of 95 races survive. The pooled shape:

| | before | after |
|---|---|---|
| SOF | **−0.0148** | +0.0646 |
| MED | +0.0307 | +0.0455 |
| HAR | +0.0369 | +0.0394 |

The old ordering was hard > medium > soft, with the soft improving as it aged —
a soft tyre that wears slower than a hard, and backwards. The new one is soft >
medium > hard, which is the only ordering a set of compounds admits. **That was
in the repository for four days, in the model every pit call runs on, and no test
failed.**

And the break-even, which is the number that matters:

| circuit | before | after |
|---|---|---|
| **Zandvoort** | **47** | **22** |
| Montréal | 57 | 30 |
| Monaco | 36 | 21 |
| Jeddah | 46 | 22 |
| Silverstone | 22 | 22 |
| Spa | 10 | 10 |
| Sakhir | 11 | 13 |
| Monza | 30 | 31 |

The circuits that were already clean do not move. That is the shape a
contamination fix should have, and it is the reason to believe this one rather
than the tidier story I nearly shipped this morning.

**The tests all passed before and after, again.** Twenty existing degradation
tests build five *identical* synthetic races, where a median and a pooled
least-squares are the same number by construction — they could not have caught
this and did not. The new robustness test fails at 0.529 against 1.134 on the old
aggregation, which is almost exactly the real Zandvoort signature, and I checked
that by putting the old aggregation back rather than by assuming it.

**Left standing, and said out loud rather than fixed:** no cliff term is
identified on any compound now — all three quadratics came back negative and were
refit without them, so every long stint is a straight line, which is the
optimistic direction. The fit warns about it instead of printing `+0.00000` as
though a zero had been measured. Jeddah lost its factor entirely and falls back
to the field average. And Le Castellet and Monaco rest on one usable race each,
which is why the dashboard now prints the race count next to the factor: 1.05x
from three races and 1.05x from one are the same number and not the same claim.

Fourth finding in a week of the same kind, and the clearest yet: not wrong code,
but a measurement that could not say what it appeared to say — and, this time, a
guard written to catch exactly this failure that was looking at the wrong level
of aggregation to see it.

---

## 2026-08-26 (later) — A latency budget, missed, then met

`PLAN.md` §6.4 wanted p50/p99 from packet arrival to published recommendation,
with a stated budget and a published histogram, on the argument that F1 teams
hire for real-time systems and a p99 is harder to fake than an accuracy number.
The feed had been tracking two things that sound like this and are not: `lag`,
the age of a message when it arrives, and `decode`, turning a frame into events.
Neither is the pipeline.

**The first measurement was flattering, twice over, and both had the same shape
as everything else found this week.**

Fourteen of seventy-two samples landed in the sub-millisecond bucket. Those were
cycles where the pace fit was refused - no usable model yet, so no simulation
ran. Counting a decision that never happened as a fast decision moved the median
from 1250ms to 677ms, nearly halving it. And the feed lag came out at a mean of
**278,345 seconds**, which is not a network problem: replaying a recording made
three days earlier, the "lag" is the age of the recording. Lag is now taken only
against a live feed, and never folded into the total, because it measures F1's
pipeline and the internet rather than this engine.

**Then the honest number, and it missed.** Over 49 real decisions at a fixed
1,500 simulations: p50 1250ms, p95 2814ms, **p99 3222ms against a 2s budget, over
on 13 of 49**. The budget was written down before the measurement and stayed
written down after it.

**§10 had already named the fix**, in June, under "simulation too slow for live
use": vectorise, reduce N adaptively, measure before optimising. Measured, so:
cost is near-linear in simulation count, which makes the correction a ratio.
Damped, because controlling on the last decision while being judged on the tail
oscillates - one slow lap halves the count and the next doubles it straight back,
and the test for that asserts the swing rather than the level.

First attempt: 13 misses down to 1. The one remaining was the *first* decision,
which the controller by definition cannot correct, and with 49 samples one
uncorrected outlier is the entire p99. So it now starts below the ceiling and
earns its way up rather than spending the budget on the single lap with no
evidence behind it.

| | fixed 1,500 | adaptive |
|---|---|---|
| p50 | 1250ms | 1158ms |
| p95 | 2814ms | 1306ms |
| p99 | 3222ms | **1505ms** |
| over budget | 13/49 | **0/49** |

A floor of 300 simulations, below which the margin between two options is
sampling error rather than a decision - and hitting it sets a flag that shows on
the dashboard, because at that point the budget is being missed by the model
being too expensive, not by the controller being slow. Degrading quietly would be
the worst of the available behaviours.

**What I actually like about this one** is that it is the first thing this week
where the loop closed inside a day: a number was written down, the system missed
it, the plan's own mitigation was implemented, and the number was met - with the
before and after both in the repository. The three findings before it were all
"the measurement was wrong". This one is "the measurement was right and the
system wasn't", which is a much more comfortable kind of problem to have.

---

## 2026-08-26 — The scorecard could not be read, and why

Sunday's report has a row that says `Brier (points) 0.0010 / 0.0000 / worse*`. A
baseline of exactly zero is not a hard benchmark, it is a broken question, and I
had been reading past it for three days while tuning the models it was supposed
to be grading.

**The evaluation was structurally uninformative and no amount of model work
would have fixed it.** The engine advises one car, because a pit wall has one car
to advise. So a race produces about fifty calls, and at Zandvoort nearly all of
them were on whoever led — a car that finished where it started. Every
`p_points` sat at 0.98, the naive baseline was flawless, and 41 of 49 calls
landed in a single calibration bucket. The reliability diagram, which `PLAN.md`
§6 calls the most persuasive artifact in the repository, had one populated band.

**The fix is a distinction I should have drawn at the start.** A *recommendation*
is expensive and singular — thirteen candidate strategies simulated for one car,
1.68s. A *forecast* is cheap and plural — where does everyone finish — and the
simulation already computes it, because the field is simulated jointly. One run
returns a (1500, 22) array of finishing positions.

Measured: **0.155s for the whole field, against 37s to run a recommendation for
each of 22 cars.** A factor of 240, and the reason a calibration curve is
affordable at all. Fifty concentrated claims become 1,078 spread across cars
whose outcomes genuinely differ.

**And the curve immediately says something the old one could not:**

| band | n | said | happened |
|---|---|---|---|
| 0–20% | 872 | 1.0% | 1.8% |
| 20–40% | 51 | 29.0% | 33.3% |
| 40–60% | 24 | 48.8% | 16.7% |
| 60–80% | 47 | 73.0% | 59.6% |
| 80–100% | 84 | 91.8% | 97.6% |

Overconfident through the middle — when it says 73% it happens 60% of the time —
and slightly *under*confident at the top. That is the first genuine, actionable
statement about this engine's calibration the project has been able to make, and
it was invisible while every claim was about a leader cruising to a win.

The headline numbers are mixed and that is fine: **+50.8% skill on P(win)**,
+21.5% on points, and **−5.6% on top-three** — beaten by the naive forecast on
the one question where track position is stickiest. Mean position error 1.53
against a baseline 1.13. A model that beats a strong baseline on two of three
questions and loses the third is a normal model; the previous −167% was a bug.

**Kept separate, deliberately.** Forecasts go in their own file and are committed
a lap at a time rather than a car at a time. They are a different claim from a
recommendation — settled at the flag with no judgement required — and folding
them together would let a thousand easy forecasts bury fifty hard calls, which is
exactly the kind of averaging this project exists not to do.

**The pattern, four days running.** Sunday: a decision layer with no "whether"
option. Monday: a pace model extrapolating past its own data. Today: a scorecard
whose baseline was degenerate. Each one produced a confident number, none of them
errored, and every test passed throughout. The recurring failure here is not
wrong code, it is a measurement that cannot say what it appears to say — and the
only defence I have found that works is to look at the distribution behind the
number rather than the number.

---

## 2026-08-24 — Pooling 95 races, and what survivorship does to a tyre curve

`PLAN.md` §5.2 asked for hierarchical degradation priors pooled across races, on
the argument that one race cannot identify a cliff. Built it: 95 races, 85,587
laps, tyre ages out to 78, entirely from the local FastF1 cache at no API cost.

**Pooling lap times is meaningless, so what pools is the part attributable to
tyre age.** A lap at Monaco and a lap at Monza share no scale. Each race is fitted
for its nuisance structure - driver pace, the fuel-and-evolution trend, each
compound's baseline - and subtracting it leaves degradation plus noise, in
seconds, which means the same thing everywhere.

**A bug I nearly shipped, and the synthetic test that caught it.** My first
version put only a *linear* age term in the nuisance fit, reasoning that the
residual keeps whatever the line missed so the delta still holds the whole age
effect. That reasoning is wrong, because a quadratic in tyre age is partly
collinear with the things being subtracted: its mean goes into the compound
offset, and the part trending with race lap goes into the fuel term. Measured
against synthetic data with a known cliff of 0.00250, the linear-only nuisance
fit recovered **0.00098 - 61% of the curvature eaten** - and inflated the linear
rate from 0.040 to 0.093 to compensate. Carrying `age²` through the nuisance and
zeroing both age columns recovers 0.00214. Without a known answer to check
against I would have shipped the first version and believed it.

**And then the pooled cliff still came out zero.** Which is where it got
interesting, because with 95 races the answer is not "not enough data". So I
looked at the curve instead of fitting it:

| compound | age 0-4 | 10-14 | 20-24 | 30-34 | 40-44 | 50-54 |
|---|---|---|---|---|---|---|
| HAR | +0.10 | +0.48 | +0.81 | +0.84 | +0.82 | +1.55 |
| MED | +0.11 | +0.44 | +0.62 | +0.66 | +1.76 | — |
| SOF | −0.29 | +0.21 | +0.21 | **−0.61** | — | — |

The soft is the tell. A tyre thirty laps old cannot be *faster* than one fifteen
laps old. What that measures is **survivorship**: a car whose tyres are going
away gets pitted, so the sample still circulating at age 30 is made of precisely
the stints that were not degrading. The selection strengthens with age, and
pooling more races sharpens the artifact rather than removing it.

So the observed curve is *concave* where physics says convex. An unconstrained
quadratic fitted to it comes back **negative** - a tyre improving with age - and
the non-negativity constraint I added yesterday floors it at zero. The zero was
never "no cliff exists"; it was the constraint refusing to encode a nonsense, and
I had been reading it as a finding.

**What the model does about it.** The shape is fitted only up to the age at which
the binned curve stops rising - found per compound, not assumed: soft turns at
19, hard at 29 - and **continued linearly beyond rather than flattening**.
Flattening is the artifact; a straight line is the smallest claim that is not
knowingly wrong, and it does not tell the engine a tyre lasts forever. Fitting
through the plateau is what had made the pooled soft look like it degraded at a
fifth the rate of the hard.

**A second sign error, laundered by shrinkage.** Melbourne came out at 0.06x the
field average - essentially "tyres do not wear here" - and the raw scale behind
it was **−0.64**. Lusail and Mexico City were negative too. Shrinking a negative
number toward 1.0 turns it into a small positive one that looks entirely
plausible, which is a good description of how a sign error survives review. Those
circuits are now rejected rather than shrunk, and fall back to the field average
with a warning naming them.

**Circuit factors that survive the fix rank the way a tyre engineer would
expect**: Sakhir 2.48x, Spa 2.27x, Barcelona 2.19x, Budapest 1.41x at the top;
Zandvoort 0.50x, Montréal 0.39x at the bottom. Zandvoort being genuinely
low-degradation is consistent with the near-flat hard-tyre wear measured directly
from Sunday's race.

**What it bought, and what it did not.** Re-running the 49 Dutch GP calls with
the prior, matched lap-for-lap:

| | Brier (top 3) | skill | on unobserved tyre ages |
|---|---|---|---|
| live | 0.3820 | −167.4% | 31 / 49 |
| stay-out option | 0.0585 | +59.1% | 31 / 49 |
| + pooled prior | 0.0837 | +41.4% | **0 / 49** |

The prior scores *worse* on this race and is still the better model. Its value is
the last column: two thirds of the calls used to rest on tyre ages nobody had
ever run, and now none do, because the evidence reaches to 78 laps instead of 36.
Forty-nine calls from one afternoon, all advising a leader who won comfortably,
cannot separate +59% from +41% and I am not going to pretend otherwise in either
direction.

**The honest summary of three days.** The engine's late-race preference for
staying out is not the modelling error I took it for on Sunday. Measured
degradation over the stint lengths teams actually run is genuinely small - one to
three seconds - against a 22.5-second stop. Once the mandatory change is done,
staying out often *is* right, and real teams stop for track position, the tyre
rule and safety cars rather than raw wear. What was wrong was never saying which
calls it could support.

---

## 2026-08-23 (later) — The cliff term, and a hypothesis the data refused

Yesterday's post-mortem blamed the 47-of-49 "stay out" calls on a degradation
model that was linear where `PLAN.md` §5.2 specified `α·age + β·age²`. The
quadratic term is now implemented. It did not help, and finding out *why* was
worth more than the fix.

**The term is there and it works.** Fitted with a non-negativity constraint,
because a negative quadratic is a tyre that gets faster the longer it runs and
extrapolating one actively rewards never stopping - the exact failure the term
exists to prevent. Where the unconstrained fit wants a negative γ the compound
is refit without it rather than clamped, so its α is not left carrying the bias.

**On synthetic data it recovers the truth to three decimals**: a true γ of
0.00300 comes back as 0.00297, and a genuinely linear compound picks up no
spurious curvature.

**On real races it fits ≈ zero.** Zandvoort: hard 0.00000, medium 0.00000, soft
0.00031. Hungary: hard 0.00008, the rest zero.

So I tested the obvious objection - that the estimator is simply too weak
against a 0.88 s residual. It is not. Regenerating the synthetic data at the
*real* noise level and real stint lengths, a true cliff of 0.0030 still comes
back as 0.0032. An effect of the size that would matter is comfortably
detectable; the data says it is not there.

**The honest conclusion is that within the stint lengths teams actually run,
degradation at these two circuits really is close to linear.** The cliff is a
real phenomenon, but it lives past the point where anyone runs a tyre, and my
hypothesis about why the engine wants to stay out was wrong.

**What was actually wrong is that the model cannot see past its own data**, and
was not saying so. Over 46 laps the fitted linear rate gives the hard tyre 2.0
seconds against a 22.57 s stop, so stopping can never win - but no hard stint at
Zandvoort ran past 36 laps, and nothing in the data says what lap 50 looks like.
That is truncation of the covariate, not noise, and no curve-fitting fixes it.
Teams pit before the cliff, so the steep part is absent *because* it is steep.

So the fit now records `observed_max_age` per compound, and an option is flagged
when it needs a tyre older than anything seen. Re-running the 49 Dutch GP calls:
**31 of them, 63%, rest on tyre ages never observed.** And the flag discriminates
exactly where it should:

| lap | call | tyre age needed | ever seen | |
|---|---|---|---|---|
| 26 | stay out | 49 | 21 | guessing |
| 71 | stay out | 23 | 33 | supported |

Which reframes yesterday's +59.1% skill properly. The late-race stay-out calls -
the ones that carry the score - are well inside the evidence. The mid-race ones,
where staying out means running 46 laps on one set, were never supported by
anything and are now marked as such rather than quietly averaged in with the
rest.

**The methodological point, which is the part I want to remember.** Both
yesterday and today the failure was a model answering a question outside the
range it had any evidence for, and answering it in a confident voice. The
decision layer did it by having no "whether" option; the pace model did it by
extrapolating a straight line into tyre ages nobody has run. A fit that reports
`observed_max_age` alongside its coefficients is making a smaller claim than one
that reports coefficients alone, and the smaller claim is the true one.

**Still open, and now clearly the next thing.** Identifying a cliff needs stints
long enough to contain one, which no single race provides. `PLAN.md` §5.2 already
called for hierarchical priors pooled across races, and the pit-loss model showed
the pattern works - 87 races out of the local FastF1 cache at no API cost. That
is how the extrapolation range gets extended honestly, rather than by assuming a
curve.

---

## 2026-08-23 — First live race: it worked, it lost to the baseline, and why

Zandvoort. The system ran unattended for three and a half hours and did what it
was built to do: 14 MB and 80,535 lines captured, one mid-race feed drop
reconnected without a gap, **49 pit calls committed to git before the laps they
referred to**. `git log predictions/` shows commits landing at 16:04, 16:05,
16:07 while the race was still running. That artifact now exists and cannot be
manufactured after the fact, which was the entire point.

Then it lost to the baseline by 167%.

**Brier (top 3) 0.3820 against a baseline 0.1429. Mean position error 2.50
against 0.76.** The baseline is "everyone finishes where they are now". Track
position is sticky in F1, so that is a strong benchmark — but negative skill of
that size is not a near miss, it is a systematic error.

**The cause, and it was in a docstring the whole time.** The decision layer
frames the question as *when* to stop, never *whether*: "staying out is just a
stop with a larger delay, evaluated on exactly the same footing." That is sound
while a mandatory tyre change is outstanding. It expires the moment the car has
stopped, and nothing in the code noticed. Every delay clamps at the flag, so by
lap 71 all twelve options had collapsed onto lap 72 — which is why those entries
carry `margin +0.00`, twelve identical answers dressed as a decision. It advised
pitting the race leader on lap 71 of 72 and put his expected finish at P4.90.
Norris won.

Fixed by offering a real `stay out` option, gated on the car having stopped at
least once — which is exactly when it becomes legal, and exactly when the old
framing's premise runs out. `planned_pit=None` already meant "not planning to
stop" in the simulation, so no new machinery underneath.

**Re-scored, matched lap-for-lap and car-for-car against the live ledger** — same
lap, same driver, same state, one variable changed. Post-hoc and labelled as
such, in `reports/rescore/`; the live 49 stand untouched, because a ledger you
rewrite when it embarrasses you is not evidence.

| | live | rescored |
|---|---|---|
| Brier (top 3) | 0.3820 | **0.0585** |
| skill vs baseline | −167.4% | **+59.1%** |
| mean position error | 2.50 | **0.48** |

It now beats the baseline it lost to, and mean expected position across the 49
calls moves from P4.26 to P2.08. The two calls that still say *pit* are laps 21
and 25 — the only two where the car had not yet made its mandatory stop, so the
guard held.

**But 47 of 49 now say "stay out", and that is not a victory.** At lap 26 that
means running 46 laps on one set of tyres, which no team would do. So I checked
the arithmetic the model is actually doing, and it is damning: fitted degradation
is **+0.044 s/lap on the hard**, so 46 laps of tyre age costs **2.0 seconds**,
against **22.57 s** for a pit stop. Once the mandatory stop is done, stopping can
never be worth it. The engine is not choosing to stay out; it has no arithmetic
under which stopping wins.

Two reasons, and both were foreseeable:

- **The degradation model is linear in tyre age.** `PLAN.md` §5.2 specified
  `α·age + β·age²`, the quadratic term explicitly there to capture the cliff.
  The implementation has only `α_c · tyre_age`. A model with no cliff term cannot
  represent a cliff.
- **The data is censored, and censored in exactly the wrong direction.** Teams
  pit *before* the tyre falls off. The steep part of the curve is therefore
  almost absent from the observations, and a linear fit through the flat part
  extrapolates a tyre that lasts forever.

So today's headline is honest but narrow: a real bug was found and fixed, and the
forecast stopped being dragged down by a phantom stop. The *strategy* logic
underneath is now biased the other way, for a different reason, and the improved
Brier score does not test it — the ledger grades finishing-position forecasts,
not whether the call was the right call. Worth stating plainly before anyone
quotes +59.1% at me, including me.

**What the scoreboard was for.** The plan said the first live race would break
somewhere and that a public post-mortem beats a suspiciously clean debut. It
broke in the decision layer, the ledger caught it within hours, and the fix is a
regression test that fails on the exact lap-71 case. That is the machinery
working, not the machinery being embarrassed.

Next: the cliff term, and censoring-aware degradation. Until then the engine's
late-race calls should be read as "the forecast is sound, the recommendation is
not yet".

---

## 2026-08-22 (later still) — The fat tail, and two ways to get it wrong

Pit loss was measured this afternoon but still drawn from a symmetric normal. That gets the shape
wrong in the one direction that matters: a stop cannot go meaningfully *better* than a clean one —
the pit lane has a speed limit and the stationary time has a floor — but it can go very much worse.
And a marginal pit call is decided by the expensive futures, not the typical one.

**The distribution, once you look at it.** Excess over each race's own median, pooled across 2023–25
so the circuit constant drops out: p75 +1.0 s, p90 +2.6 s, p95 +8.9 s, max +30 s. Firmly
right-skewed, as expected.

But also p1 **−5.4 s**, min −11.0 s. A stop cannot cost eleven seconds *less* than the median, so
that left tail is measurement, not physics: the out-lap runs on fresh tyres against a baseline of
worn ones, so genuine tyre-age gain is being subtracted from the measured pit loss. The median
absorbs it, and the core spread is therefore an upper bound on true pit-lane variability rather
than an estimate of it. Worth knowing before anyone reads 1.4 s as the real scatter of a pit stop.

**First way to get it wrong: penalties.** 3.3% of stops came out more than 12 s slower than the
race median, which is an order of magnitude above the real rate of catastrophic pit stops. The
empirical p99 was +20.5 s, which is *suspiciously exactly* a drive-through. A served time penalty
is added to the stationary time, so in lap data it is a pit stop that went badly — indistinguishable
from a botched one. Race control announces them, but `RacingNumber` is null on those messages and
the car number lives only in the text, so it has to be parsed out of "FOR CAR 55 (SAI)". Excluding
the 134 stops that served one halves p95, from +8.95 s to +4.88 s.

This mattered more than a tidier number. An over-fat tail is not a conservative error: it tells the
simulation that stopping carries a risk it does not carry, and biases every call against pitting.
Getting the contamination out was the difference between modelling botched stops and modelling the
stewards.

**Second way: double-counting the core.** The obvious estimator — botch rate = fraction of stops
more than 2 s over the median — is wrong, and quietly. With a spread of 1.4 s, about 7% of
*perfectly clean* stops clear +2 s on ordinary scatter alone. Counting them as botched inflated the
rate from a real 5.0% to 12.1%, and the simulated P(stop >2 s slow) came out at 17.6% against an
empirical 12.1%. Subtracting what the core already explains, and taking the scale from the mean
rather than from the same threshold count, fixes it: fitted rate 5.0%, scale 3.81 s, and the
mixture now reproduces the empirical mean excess *exactly* and P(>2 s) to within 0.2 points.

**Where it deliberately stops.** Above +15 s the model does not reach, and the empirical p99 sits
above that cap. Beyond there it is a front wing change, a repair, or a penalty the parser missed —
a different event. Discovering that the >15 s outliers carried **half the total mean excess**
(+0.62 s pooled, +0.29 s in-scope) was the moment this stopped being a rounding argument. The
honest cost is that a genuinely catastrophic stop — the stuck wheel nut that costs half a minute —
is not modelled either, because in lap data I cannot tell it apart from damage.

**What it moves.** Leclerc, Hungary lap 34, 6,000 sims: expected P4.781 symmetric against P4.879
with the tail, top-3 31.9% against 30.1%. Modest, and it should be — a tail that swung calls around
would mean I had fitted the contamination rather than the phenomenon.

**A test of mine that was passing by luck.** `test_the_model_overrides_the_flat_config_constant`,
written this afternoon, put two cars 30 s apart and asserted the pit-loss model changed the expected
finishing position. It cannot: the leader wins every simulation whatever a stop costs, and the
expected position saturates at exactly 1.0. It had been passing on floating-point noise between two
identical answers, and the tail made both land on 1.0 at once. Any assertion about pit loss has to
be made where track position is actually contested, so it now runs on a three-car field within five
seconds. A test that cannot fail for the right reason is worse than no test, because it is counted.

---

## 2026-08-22 (later) — Pit loss, and a lookup that had been failing in silence

The last hard-coded constant in the engine was pit loss: a flat 20.0 s ± 1.2 for every circuit,
carried since Phase 3 because the plan called for a per-circuit measurement and Phase 3 had a
Monte Carlo engine to build. It is the number the *timing* of every call rests on.

**The measurement.** For each stop, the quantity the simulation actually adds — total time lost
against staying out, `(in_lap - baseline) + (out_lap - baseline)` — against a *local* per-driver
baseline of green, accurate, non-pit laps within five laps either side. The local baseline is what
makes this work without modelling anything else: fuel load, track evolution and the driver's own
pace are all near-constant across a fifteen-lap window, so they cancel rather than needing
correction. 89 usable races, 2,066 stops, from the FastF1 cache at no API cost.

**It validates against a number I did not fit.** Spa comes out at 18.40 s raw. `PLAN.md` wrote in
June, from a published source, that Spa is the cheapest stop of the era at ~18.4 s. Two independent
routes to the same figure is the only real evidence an estimator of this kind is measuring what it
claims.

**And the constant really is constant.** Monza across four seasons: 25.23, 25.29, 25.82, 25.29. The
plan's claim that this is the most stable number in the sport is not rhetoric. Which is precisely
why one flat value was the wrong model — it is reliable, it is just *different everywhere*, and the
calendar spans about nine seconds from Spa at 19.5 to Lusail at 25.6.

**Three filters, each removing a way the number would be wrong rather than merely noisy.** Stops
under a safety car are excluded, because they are genuinely cheaper and the simulation already
discounts that separately — folding them in would discount it twice. Stops whose reference window
disagrees with itself by more than 1.5 s are excluded, which is what keeps wet and drying races
out of a dry constant without needing to know which races were wet. And a race contributes its
*median*, not its stops: the 2023 Dutch GP alone yields 34 measurable stops at a median of 31 s,
and pooling stops would have let one chaotic afternoon define Zandvoort's constant.

**Zandvoort: 22.58 s, not 20.0 s.** Tomorrow's race was being simulated with a stop 2.6 s cheaper
than it is. On the Hungary recording, correcting to Budapest's 21.62 s moves Leclerc's lap-34 call
from an expected P4.60 to P4.86 and — the part that matters — narrows the margin over the next
option from +0.30 to +0.18. Same call, honestly less certain. That margin is what the engine uses
to decide whether to say "marginal" instead of dressing a coin-flip as a decision.

**The bug this uncovered is worse than the gap it fixed.** Building a per-circuit lookup meant
checking that per-circuit lookups work, and they did not. These models are fitted on FastF1's
`Location` and queried at runtime with the name the live feed sends, `Meeting.Circuit.ShortName`.
**Nine of twenty-seven circuits spell those differently.** `circuit_factor.get(name, 1.0)` returned
the neutral default and nothing reported it — no error, no warning, just the model quietly
declining to use what it knew.

So the 2026 Hungarian GP — the one race this system has actually run against, the race every number
in this repo is fitted on — used a safety-car factor of 1.0x when the fitted value was 0.58x. A
73% overestimate of safety-car risk, in the analysis I have been treating as the baseline. Barcelona,
Monaco, Montréal, Singapore, São Paulo and Yas Marina were all equally inert, which is to say the
per-circuit hazard model had been switched off at a third of the calendar since the day it was
written.

I did not write the alias table from memory, and the reason is that a wrong entry there maps one
circuit's history onto another and *still* nothing errors — a worse failure than the one being
fixed, and equally silent. `scripts/circuit_aliases.py` reads both spellings out of F1's own session
info for every cached race and prints the pairs that disagree, with `Circuit.Key` alongside as the
one genuinely stable identity. Re-run it when a season is added.

**The lesson worth keeping** is that both of today's findings — the ledger that was never wired up,
and this — are absences rather than errors. Nothing failed. Nothing logged a warning. Every test
passed. A `.get(key, default)` with a sensible default is a decision to fail silently, and I had
written two of them into the parts of the system whose whole purpose is to be checkable.

**Still not done:** the spread is symmetric, and the real stop distribution has a long right tail —
a botched stop is ten seconds slow, a good one is never ten seconds early. The plan asked for that
tail explicitly. It is the next thing.

---

## 2026-08-22 — The night before Zandvoort, and the gap that would have wasted it

Race-day preflight, the day before the first live race. The suite is green, the endpoint still
answers unauthenticated, and the models know the circuit. One thing was missing, and it was the
only one that mattered.

**The dashboard never logged anything.** `Engine._compute` built a full `Recommendation` every lap
and then flattened it into an `Advice` for the screen. `PredictionLog` was wired into `backtest`
and `report` — both of which run against a *finished* recording — and nowhere else. Every one of
the 28 predictions in this repo was made after the fact, against a race whose result was already on
disk.

So tomorrow, as built this morning, would have produced a nice screen, a ~200 MB recording, and
zero live track record. The README already claimed otherwise. The plan said, in June, "build the
commit step into the live loop so it happens automatically, not by hand" — and then five phases
happened and nobody checked that sentence against the code.

That is the failure worth writing down: not a bug, an *absence*, in the one feature the whole
project is a delivery mechanism for. Nothing failed a test, because no test asserted it. The engine
worked. The dashboard was pretty. The thesis was unimplemented.

**Fixed, with the guards that keep a ledger meaningful rather than merely full.** Predictions are
written only when `LapCount` reports a race — practice and qualifying never send it, so a dashboard
left running through FP1 records nothing and could not be scored against a classification anyway.
Only once per lap, because F1's feed drops after about two hours and a Grand Prix *is* two hours,
so the reconnection that replays the state snapshot and revisits a lap is the expected path, not
the exception; logging it twice would double-count that call in every score drawn from the file.
And never fatally — a ledger failure costs the calls, not the engine.

**The CLI refuses to commit predictions made from a `--replay`.** This one is not defensive
programming, it is the whole argument. A replayed race contains its own outcome; a commit timestamp
on a call made from it proves nothing, and mixing those into the same file as live calls would
quietly destroy the evidentiary value of every honest entry beside them. `--no-commit` still allows
a rehearsal.

**A rehearsal that lied, and why.** First end-to-end run against the Hungary recording logged
*nothing* while replaying all 76,979 events. Not the guards — `MIN_SECONDS_BETWEEN_ADVICE` is 8
seconds of wall clock, and at unbounded replay speed the whole race folds in 6.8 s, so exactly one
advice attempt fired, at lap 1, where the pace fit is correctly not yet identified. Live, laps are
~80 s apart and the throttle never binds. Worth knowing before reading a quiet dashboard tomorrow
as a failure: at max speed this system is *supposed* to look idle. With the throttle neutralised
the real path ran — 47 calls, one per lap from 24 to 70, no duplicates, and laps 1–23 refused while
the design was unidentified.

**Zandvoort is a good first race for this engine.** Shrunk safety-car factor 1.45x, third of 26
circuits behind only Melbourne and São Paulo, on four races. Over 72 laps that is a 72% chance of a
safety car and 87% of some neutralisation. The part of the simulation that compresses the field and
discounts a stop taken under a neutralisation is the part most likely to be *exercised* tomorrow —
and most likely to be caught being wrong, which is better.

**Still open, and going in as known.** Pit loss is a flat 20.0 s ± 1.2 for every circuit; the plan
called for a per-circuit constant measured from history and never got one. Zandvoort's real number
is close enough to 20 s that tomorrow is not the day to change it, but every call is sitting on an
assumption rather than a measurement, and the next quiet week should fix it. The compound
confounding from Hungary is unchanged — Zandvoort is the second data point that starts to break it.

---

## 2026-08-10 — Making the anti-rot rule executable

Two days ago the audit found the README quoting numbers the code no longer produced — the hazard
table stuck on the 94-race fit, the strategy example predating the running-order fix. I fixed the
text and wrote down the real lesson: the numbers that stayed honest were the ones a command
regenerates, and the two that rotted were hand-pasted with nothing behind them. Writing that down is
not the same as fixing it, so today it becomes a tool.

`scripts/readme_examples.py` re-runs the four commands the README quotes — `laps`, `hazard --kind
any`, the lap-34 `strategy` call, `report` — and prints each block under the heading it belongs to.
Refreshing the README is now a run and a diff instead of a paste taken on trust. It deliberately does
not edit the file: it prints the current truth beside where each block lives and leaves the paste to
a human, because a script that rewrites its own documentation is a new way to be silently wrong.

Two small things fell out of building it. The strategy block needed the same trim the README uses —
three options then `...` then the undercut line — so the tool reproduces that rather than dumping all
twelve, which means its output is paste-ready rather than merely correct. And `report` writes a file
as a side effect; pointing `--out` at a tempfile keeps the generator from littering `reports/` every
time it runs, the same discipline the prediction commits already follow.

Ran against today's code it prints exactly what the README now carries, which is the point: the check
that would have caught the 8 August drift is green because the drift is already fixed. The value is
the next time — a model change that moves a number will now show up as a diff the moment anyone runs
this, instead of surviving to the next person who reads the file closely.

---

## 2026-08-08 — An audit, and which numbers rot

No new feature today — a pass back through every phase to check nothing had quietly drifted since
the attrition work. The code held up: 263 tests pass, lint and format clean, and the CLI still
reproduces the documented output for `laps`, `hazard`, `strategy` and `report`.

The README did not, in two places, and the pattern in *which* two is the useful part.

**The safety-car block was the 94-race fit.** It still read lap1 0.2234, Melbourne 2.33x, Barcelona
0.48x over four races — the numbers from before the attrition history grew the sample to 103. The
prose two lines above already said "103 races", so the table was contradicting its own caption. The
current safety-car-or-VSC fit reads lap1 0.2136, Melbourne 2.24x, Yas Island now the calmest track.
While fixing it I noticed the block is the `--kind any` view but the default `pitwall hazard`
reports safety cars alone (17% on lap 1, not 21%), so the command now says which is which.

**The strategy example was pre-fix output.** It showed LEC P3 at lap 30 stopping to an expected
P2.41 — a decisive, tidy call. Folding the recording to lap 30 today puts LEC P5, and every compound
option there sits within a tenth of the others, so the honest call is "marginal, no clear
recommendation". That example dates to the Phase 3 commit on 28 July and was never regenerated after
the 29 July running-order fix — the same bug write-up already in this logbook, quietly still on
display in the README. Moved it to lap 34, where LEC really is P3 and the engine makes a clean
"PIT now on hards", which is also the scenario in the dashboard screenshot.

**The lesson is about provenance, not arithmetic.** The numbers that stayed correct — the scorecard,
the clean-lap counts — are the ones produced by machinery: `report` and `laps` regenerate them, so
they cannot drift without the code drifting too. The two that rotted were both hand-pasted snippets
of example output with nothing regenerating them. So the fix that actually prevents a recurrence is
to generate the README's example blocks the same way the race report is generated, rather than
trusting a paste to stay true across a model change. Filed as the next chore; for now they are at
least correct again, and the Monte Carlo is seeded so they reproduce exactly.

A small reassurance in a boring pass: the things designed to stay honest did, and the things that
slipped are exactly the things the project's own philosophy says to distrust — a number without a
process behind it.

---

## 2026-08-02 — Attrition, and a hypothesis that was right after all

Every car finished, every time. Roughly one in ten does not, and a simulation without that is wrong
in a specific, one-sided way: it can never promote anyone. A car running P8 gains places when two
ahead retire, and the model treated that as impossible rather than as a one-in-ten event repeated
across seven cars.

**Fitted, not guessed.** Extending the history fetcher cost almost nothing because FastF1's cache
already held 103 races. `ClassifiedPosition == "R"` marks a retirement and the car's last completed
lap dates it. **204 retirements from 2,080 starters — 9.8% per car-race**, and 43 of those are on
lap 1.

**Lap 1 again.** The same spike as safety cars, and larger in relative terms:

| phase | hazard per car-lap |
|---|---|
| **lap 1** | **0.0207** |
| early | 0.0014 |
| mid | 0.0018 |
| late | 0.0017 |
| final | 0.0007 |

A **14× spike** on the opening lap. Two independent hazards, fitted from different columns of
different data, both saying the same thing about lap 1.

Circuit factors rank plausibly: Melbourne 1.68×, Jeddah 1.41×, Silverstone 1.33× at the top;
Budapest 0.51×, Barcelona 0.53×, Yas Island 0.68× at the bottom.

**Exposure is per car-lap, not per race.** A car that retires on lap 20 was at risk for twenty laps
and then stopped being at risk. Counting it as a full race would understate the hazard, most for
the circuits where cars fail earliest, and counting the race rather than the car would ignore that
twenty-two cars each roll the dice.

**And it measurably helped**, which is the part I did not expect. Back on 29 July I guessed the
calibration miss came from under-modelled chaos, ran a diagnostic, and concluded the guess was
wrong — position volatility already matched reality. That conclusion was right about *dispersion*
and wrong about *promotion*: the field moved the correct amount overall, but nobody was ever
promoted by a retirement ahead of them.

| | before | after |
|---|---|---|
| Brier skill (top 3) | +3.7% | **+8.5%** |
| Brier skill (points) | +1.1% | **+7.1%** |
| 0–20% calibration gap | 7.0 pts | **1.2 pts** |
| Mean position error | 3.53 | 3.69 |

Skill roughly doubled and the low-confidence band is now nearly perfectly calibrated — it says
11.2% and it happens 10.0%. Point-estimate error got slightly *worse*, which is the honest
trade: retirement variance widens the distribution, so the mean drifts from the mode. For a model
whose output is a probability, that is the right direction to trade in.

**A third circuit rename.** Monaco became "Monte Carlo" in the 2026 data — after Miami became
"Miami Gardens" in 2025. Same silent split, same fix. The alias table now carries a note to check
it whenever a season is added, because this is clearly a pattern and not an accident.

**A test that was wrong again.** I asserted a retired car always classifies behind the other car.
It does not when *both* retire — then they are ordered by distance covered, which is how F1
actually classifies them, and the quick car can legitimately be ahead. Now isolated to runs where
the other car finished.

---

## 2026-07-31 — Reconnection proved, and there is no FP2 to rehearse on

The plan was to dress-rehearse the live path on FP2 at Zandvoort. **Zandvoort 2026 is a Sprint
weekend, so there is no FP2.** The format is one hour of practice and then straight into
competitive sessions:

| | session | Irish time |
|---|---|---|
| Fri 21 Aug | FP1 | 11:30–12:30 |
| Fri 21 Aug | Sprint Qualifying | 15:30–16:14 |
| Sat 22 Aug | Sprint | 11:00–11:30 |
| Sat 22 Aug | Qualifying | 15:00–16:00 |
| Sun 23 Aug | **Race** | 14:00–16:00 |

Friday is a better rehearsal than FP2 would have been anyway: two live sessions separated by three
idle hours exercises capture, the idle backoff, and reconnection in one unattended run.

    nohup ./scripts/scheduled_record.sh "2026-08-21 11:15" data/raw/2026-netherlands-friday.txt 320 &

**Reconnection is no longer the untested gap.** It was the one thing I had flagged as only
exercised against forced local failures, and F1's feed drops after roughly two hours while a Grand
Prix *is* two hours — so the failure mode is the expected case, not the exceptional one.

Two levels of evidence now. Fault injection in the test suite drives the retry loop through drops,
escalating backoff, the cap, the reset after a good connection, and cancellation. And against the
real endpoint, with the silence timeout cut to six seconds to force genuine drops: **11 successful
reconnections in 75 seconds**, each a full negotiate → connect → handshake → subscribe → snapshot,
with all 22 cars still in state afterwards. The backoff held at 1s throughout, which is the
reset-after-success path working in the wild rather than only in a test.

**A bug in the test helper, which is still worth writing down.** My fake feed raised scheduled
failures with `isinstance(step, Exception)`. `asyncio.CancelledError` derives from
`BaseException`, not `Exception`, so the cancellation case never raised — the helper tried to
*iterate* the exception instead, the loop caught the resulting `TypeError` as a connection drop,
retried forever, and the suite hung for seven minutes instead of failing. The same confusion in
production code would make a process refuse to shut down. `BaseException` in the helper, and the
real code already had it right: it re-raises `CancelledError` before the generic handler.

---

## 2026-07-30 — Dashboard

A live timing tower, the current pit call with its ranked alternatives, undercut threats and feed
health, pushed over a websocket. Deliberately small: the dashboard is evidence the engine works,
not the product.

The design decision that matters is that it runs off a `RaceFeed`, so it is identical live or on a
recording. `pitwall dashboard --replay ... --speed 20 --skip 62` reproduces the Hungarian GP from
lap 30 in about a minute, which means it can be demonstrated on any Tuesday rather than once a
fortnight.

**The simulation runs in a worker thread.** A twelve-option decision is a second or two of numpy,
and running it on the event loop would freeze ingest and the screen exactly when a strategy call is
being made. The last completed answer stays up while the next is computed.

**A subtle bug worth writing down.** Every websocket upgrade was rejected with `403`. The route was
registered, the REST endpoints worked, and the server logged nothing. Turning on trace logging gave
it away:

    Send {'type': 'websocket.close', 'code': 1008,
          'reason': [{'loc': ['query', 'socket'], 'msg': 'Field required'}]}

FastAPI was treating `socket: WebSocket` as a *query parameter*. `from __future__ import
annotations` turns every annotation into a string, and FastAPI resolves those against the module
namespace — but `WebSocket` was imported *inside* `build_app`, to keep fastapi an optional
dependency. Unresolvable annotation, so it fell back to "unknown parameter, must be a query param",
and reported a missing field rather than an import problem. Dropping the future import from that
one module fixes it, because the annotation is then evaluated where the import is in scope.

**And one the screenshot caught.** Running the dashboard mid-race showed most of the field on an
unknown tyre, and the leader's gap column reading `LAP 37`. Two causes. `--skip` used
`ReplayFeed.skip_to`, which *discards* earlier events — including the stints that had already
announced everyone's compound. It now uses a new `warp_until`, which replays them at full speed and
only then starts pacing. And `GapToLeader` carries `"LAP 37"` for the leader, which the simulation
already knew to ignore but the display did not.

---

## 2026-07-29 (later) — Chasing the calibration miss, and finding two bugs instead

The last report said the model was underconfident about cars reaching the podium and guessed the
cause was under-modelled safety-car chaos. That guess was wrong, and worth recording as wrong.

**The diagnostic rejected the hypothesis.** Simulated mean |Δposition| from a given lap to the flag
tracks reality closely — 2.57 against a real 2.45 at lap 24, 1.95 against 1.82 at lap 32. The
simulation is not too rigid. Only lap 16 was out, and wildly *over*-dispersed at 7.42, which
pointed somewhere else entirely.

**Bug 1: the race leader was being simulated from last place.** Looking at the individual misses
rather than theorising: `lap 16 NOR P21 said 0.0% finished P1`. Norris was never P21 — he won.
`entries_from_state` built each car's position from `GapToLeader`, and that field is not reliably a
gap. The leader's carries `"LAP 17"` — the lap it is *on*. P2's was `None`. Both failed to parse,
and the fallback dropped unparseable cars to the back, putting the two fastest cars **112 seconds
behind the field** in every simulation. The engine then correctly concluded that a car running last
would not finish on the podium. The running order is now authoritative and gaps only refine spacing
within it, with elapsed times forced non-decreasing down the order.

**Bug 2: fits nobody should have simulated from.** At lap 16 the pace fit was rank deficient and
reported a **67-second** spread in driver pace and **+28 s/lap** of hard-tyre degradation. Early in
a race the design genuinely is not identified — few laps, one stint per car, fuel and degradation
perfectly collinear — and least squares answers anyway. `PaceFit.usable` now rejects a fit that is
rank deficient, has a positive race-lap trend, or reports physically impossible coefficients, and
the backtest publishes nothing rather than a confident number drawn from noise. Laps 12, 16 and 20
are now refused at Hungary; 24 onward pass.

**The calibration miss is largely fixed.** The 0–20% band went from *said 3.3%, happened 30.8%* to
*said 8.4%, happened 15.4%* — a 27.5-point gap down to 7.0.

**And the headline number I reported last time was inflated by the same bug.** Skill has gone from
+33.2% to **+3.7%**, and that is a correction, not a regression. The baseline scores each
prediction against its recorded position, and those positions were the corrupted ones — so the
baseline was being asked to explain how a car "running P21" won the race, failed, and made the
model look far better by comparison. The honest figure is that this barely beats assuming the order
holds. Worth stating plainly: the impressive version was an artifact, and I published it.

**Where it stands.** A milder underconfidence remains in the middle bands (said 30.6%, happened
57.1%), but on seven predictions from one race. Chasing that now would be tuning to a single
afternoon, which is exactly the failure this machinery exists to prevent. It needs Zandvoort and
the races after it.

---

## 2026-07-29 — Prediction ledger, scoring, and a leak I had shipped

Phase 5. The engine now writes every call to an append-only log, commits it as it is made, and
grades itself against what happened. This is the credibility machinery the whole project was
pointed at: anyone can publish a model that looks good in hindsight, and the only defence against
that suspicion is a commit timestamp from before the outcome was known.

Three rules keep the guarantee real. The log is **append only** — a call that ages badly stays in
it. Commits happen **immediately**, not batched after the flag when results are known. And a
prediction commit stages **only the log file**, never `git add -A`, because a commit that also
carried a source change would let a sceptic argue the model was tuned to fit.

**The bug this exposed was mine, and it was already shipped.** `pitwall strategy --lap 30` claimed
to answer "what would the engine have said at lap 30". It did not. It folded the *entire*
recording, captured a snapshot it then threw away, and simulated from the **final classification**
using a pace model fitted on **all 70 laps**. Two separate leaks of the future into a decision that
was supposed to predict it, and the output looked completely reasonable throughout — LEC showed as
P3 at lap 30 when he was actually P4. `fold_to_lap` now stops folding at the target lap, which
fixes both at once.

Worth noting how it surfaced: not from a test, but from building the scoring harness and finding
the numbers were nonsense. The leak made results *worse* (−1.2% skill), because feeding
end-of-race positions into a lap-16 simulation is garbage rather than cheating. A leak that
flattered the model would have been far harder to notice.

**The honest first scorecard**, 35 leak-free predictions across laps 16–48:

| metric | model | baseline | skill |
|---|---|---|---|
| Brier (top 3) | 0.2481 | 0.3714 | **+33.2%** |
| Brier (points) | 0.1366 | 0.1429 | +4.4% |
| Mean position error | 3.46 | 3.17 | — |

Better than "assume the order holds" at *probabilistic* top-three calls, and worse than it at point
estimates of finishing position. A genuinely mixed verdict, and the report says so rather than
quoting the flattering half.

**Calibration is the more useful finding.** In the 0–20% band the model said 3.3% and it happened
30.8% of the time. It is badly underconfident about cars reaching the podium from further back —
almost certainly because the simulation under-models safety-car chaos and overtaking, so it treats
the current order as more fixed than it is. That is a specific, actionable defect, and it came out
of the scoring machinery rather than from staring at the model.

**A scoring bug caught by its own test.** Skill is `1 - model/baseline`, undefined when the
baseline is perfect. I returned 0.0 there — "matched the baseline" — while the model was wrong on
every call. That is an error in the one direction a scoring function must never fail in, since it
flatters the model. Now reported as infinitely worse and rendered as `worse*`.

---

## 2026-07-28 (evening) — Live SignalR parser

Phase 4, and the piece the whole project was pointed at. FastF1's client connects to this same
endpoint and writes frames to disk, its docs stating plainly that it "is *not* possible to do
real-time processing of the data". That is a scope decision, not a property of the feed. This
parses the frames as they arrive, so the reducer, models and simulation built over the last two
days now run against a live race rather than a recording.

**The protocol had to be established by probing, because there is no documentation.** Two findings
matter:

*The classic SignalR endpoint is dead.* Nearly every public client and gist uses
`GET /signalr/negotiate?clientProtocol=1.5`. It now answers **401**. Anything written against that
path has stopped working, which is presumably why FastF1 moved.

*`/signalrcore` still accepts unauthenticated connections.* FastF1 wires in an F1 TV
`access_token_factory`, so it looked like login was mandatory. It is not — the negotiate returns
200 with no credentials at all. The working sequence:

1. `OPTIONS /signalrcore/negotiate` → answers 405, but sets the `AWSALBCORS` load-balancer cookie
   that every later request must carry. Without it the websocket upgrade is refused.
2. `POST /signalrcore/negotiate?negotiateVersion=1` → `connectionToken`.
3. `wss://livetiming.formula1.com/signalrcore?id=<token>`.
4. Handshake `{"protocol":"json","version":1}`, server replies `{}`.
5. Invoke `Subscribe` with the topic list.

Frames are JSON delimited by an ASCII record separator (0x1E), several per read. Type **3** is the
completion carrying the state snapshot, type **1** a feed update, type **6** a keepalive ping.

**A pleasing symmetry:** a type-1 message's `arguments` are `[topic, data, timestamp]` — exactly the
triple the recorder writes to disk. Live and recorded data therefore parse through the same code
path, which is why `SignalRFeed` and `ReplayFeed` are genuinely interchangeable rather than
approximately so.

**Verified live, with no race running.** The endpoint replies with the previous session's snapshot
and then pings, which is enough for a real end-to-end test today: 17 events in 0.32 s, folded into
the correct final Hungarian GP classification, all 22 cars. **Decode p50 0.05 ms, p99 4.6 ms.**
Feed lag is not yet measurable — snapshot events carry no timestamp, so that number only becomes
real at Zandvoort.

**The same trap twice.** Between sessions the feed sends *only* pings, which correctly produce no
events — so any deadline check written inside the `async for` body never executes and the consumer
hangs forever. It caught my first probe and then, embarrassingly, the `--duration` flag on the CLI.
The fix is to wrap the iteration in `asyncio.timeout`, not to check inside it. Worth remembering:
"no events" and "no connection" look identical from inside a for loop, and only one of them is a
problem.

**What is not done.** Reconnection logic exists and backs off exponentially, but has only been
exercised against forced local failures, not a real two-hour session drop. Zandvoort is the test.

---

## 2026-07-28 (later) — Monte Carlo simulation and the first pit call

Phase 3. Pace, fuel, degradation and safety-car hazard now feed one engine that rolls the remaining
race forward thousands of times and ranks candidate stops. `pitwall strategy` replays a recording to
any lap and asks what the engine would have said there.

**Speed: 22.6M car-laps/second.** 2,000 full 70-lap races over 22 cars in 0.14 s; a twelve-option
decision with 3,000 simulations each in 1.8 s. Vectorising over simulations rather than looping was
the right call — a pure-Python version would be minutes, which is useless inside a live race.

**The bug that mattered.** The track-position rule re-derived the running order *after* adding each
lap's times. That let any car which gained more than the following distance in a single lap swap
position for free, no overtake required — quietly deleting the entire cost of being stuck in
traffic, which is the thing pit strategy exists to exploit. Symptom: later stops were *monotonically*
better, with no interior optimum, because being released into traffic cost nothing. Enforcing the
rule against the order from the *start* of the lap fixed it, and the recommendation immediately grew
a real pit window — lap +8 beating both +4 and +14.

Two related details fell out of the same fix. Cars that pit must be exempt from defending, or a car
that has just stopped still blocks the field it was nominally ahead of. And `undercut_threats` was
giving our own car no pit plan, so it compared "they stop" against "we never stop" — not an
undercut, just the inevitable result of staying out on dead tyres. It reported an 80% threat where
the honest number was 45%.

**A test that was wrong rather than a bug.** I asserted that pitting always costs time. It does not:
at 0.08 s/lap over 30 laps, fresh rubber is worth more than the twenty seconds it costs, so the
simulator was right and the assertion was wrong. Now tested from both sides — a stop loses when
degradation is flat and pays when it is steep — which is a better test than the one I meant to write.

**Sanity checks, not just unit tests.** The suite asserts textbook dynamics: the faster car usually
wins, starting ahead is worth something, a quicker car is held up behind a slower one, safety cars
compress a 25-second lead, stopping under one is cheaper, and the undercut works. If any of those
break the model is wrong regardless of what the unit tests say.

**Known limitation, and it is inherited.** The engine currently prefers the soft compound in almost
every scenario, because the fitted degradation says soft degrades slowest. That is the single-race
confounding already logged — compound usage was separated by race phase at Hungary, so those
estimates are not trustworthy, and the simulation propagates them faithfully. The *timing* of the
stop is on much firmer ground than the *compound*. More races break the confound; one cannot.

---

## 2026-07-28 — Per-circuit safety-car hazard

No public dataset gives per-circuit safety-car rates, so this builds one:
`scripts/fetch_history.py` collects which laps ran under SC/VSC/red for every race 2022–2026, and
`models/safety_car.py` fits a discrete-time hazard over it. 94 races, 26 circuits, 68 safety cars
and 56 VSCs.

**Lap 1 is a different sport.** The headline result, and it is not close:

| phase | SC | VSC | either |
|---|---|---|---|
| lap 1 | 0.181 | 0.043 | **0.223** |
| early | 0.011 | 0.012 | 0.021 |
| mid | 0.011 | 0.012 | 0.020 |
| late | 0.011 | 0.008 | 0.017 |
| final | 0.006 | 0.007 | 0.012 |

A better than one-in-five chance of a neutralisation on lap 1, against about one in fifty for any
other lap — a full order of magnitude. Bucketing lap 1 separately was a guess when I wrote it; it
is now the single most important feature in the model. Risk then decays gently, and the closing
quarter is the calmest part of a race.

**Circuit factors rank the way a fan would expect**, which is reassuring for a number that came out
of shrinkage rather than intuition. Melbourne 2.33x, then Montréal, Zandvoort, Jeddah, Baku, Las
Vegas, Marina Bay — walls and no run-off. At the other end Barcelona 0.48x, Yas Island 0.51x,
Budapest 0.59x, Monza 0.68x — wide, forgiving, acres of asphalt.

**Two things keep the estimate honest.** Laps already under a safety car are excluded from exposure
entirely: the question is "given none is out, does one get deployed", and counting neutralised laps
would make circuits with *long* safety car periods look *safer* by inflating their denominators.
And circuit factors are shrunk Gamma-Poisson toward the field average, because four races per
circuit with one or two events is not enough to justify a raw ratio.

**Rate limit: the F1 API allows 500 calls an hour**, and a race costs several. A five-season fetch
cannot finish in one run. The fetcher is now resumable — it reloads what it has, skips those races,
saves after every success, and exits cleanly with a message when limited. First run got 39 races;
re-running took it to 94 without re-spending a single cached call.

**Bug: `Location` is not a stable circuit identity.** FastF1 recorded Miami as "Miami" through 2024
and "Miami Gardens" from 2025, silently splitting four seasons into two under-sampled entries that
shrinkage then flattened toward the mean. Nothing errored; the circuit just quietly lost its
history. Normalised via an alias map in the model rather than the fetcher, so existing data files
are fixed without re-spending API calls.

**Known gap:** red flags are collected but excluded from the `any` hazard. They are a genuinely
different strategic situation — the race stops and everyone gets a free tyre change — so folding
them in with safety cars would model the wrong thing. Monaco's modest 0.80x factor is partly this:
its 2024 incident was a red flag, not a safety car.

---

## 2026-07-26 (later still) — Fuel correction, and an identification problem

Fuel and degradation cannot be estimated one after the other: within a stint the car gets a lap
lighter at exactly the rate the tyre gets a lap older, so they are perfectly collinear. What breaks
the tie is the stint structure — fuel tracks the *race lap* and falls all afternoon, tyre age
*resets* at every stop. So both go in one model:

    lap_time = pace(driver) + β·race_lap + Σ_c δ_c + Σ_c α_c·tyre_age + ε

Two artefacts, deliberately: `models/fuel.py` is physics from published constants and works from
lap 1 with no data, which is the situation the live engine is in when a call actually matters.
`models/pace.py` estimates the same thing from a finished race, more accurately, and can calibrate
the first. That is the offline/online split the plan asked for.

**The fuel result holds up.** Fitted trend −0.0503 s/lap against a physics prior of −0.0350
(70 kg / 70 laps at 0.035 s/kg). Implied 0.050 s/kg vs a published 0.030–0.040 — above the range,
and it should be: the coefficient absorbs everything trending with race lap, which is fuel burn
*plus* track evolution as rubber goes down. R² 0.826, residual σ 0.70 s.

**Bug: no per-compound intercept.** The first version had driver intercepts and per-compound
*slopes* but no per-compound *offset*, so the model predicted identical times for every compound at
age zero. A hard tyre is genuinely slower than a soft at equal age, and the only way the fit could
express that was to inflate `α_hard`. It duly reported the hard degrading fastest — a completely
plausible number that was pure misspecification. Fixed with offsets against a reference compound.

**But the compound ordering is still not trustworthy, and this one is not a bug.** After the fix:
MED +0.090, HAR +0.086, SOF +0.071 s/lap. Soft degrading slowest is not believable. The cause is in
the usage pattern:

| Compound | median race lap | n |
|---|---|---|
| MED | 15 | 222 |
| HAR | 42 | 479 |
| SOF | 55 | 180 |

Teams ran medium early, hard through the middle, soft to the end. Compound is therefore almost a
proxy for race phase, and "degradation on the soft" and "whatever happens late in a race" are
effectively the same column of the design matrix. No estimator separates them from one race.

The estimator itself is fine — on synthetic data with staggered compound usage it recovers β and
every `α_c` to 1e-6 and reproduces the correct SOFT > MEDIUM > HARD ordering. So this is a data
identification problem, not a code problem, and `fit_pace` now detects the phase separation and
says so in its output rather than reporting confident nonsense.

This is exactly the argument for hierarchical priors across races that the plan already made.
Different circuits force different stint patterns, so pooling breaks the confound that a single
race cannot. Zandvoort will be the second data point.

---

## 2026-07-26 (later) — Clean-lap filter

Phase 2 begins. Built lap extraction (`laps/records.py`) and the clean-lap filter
(`laps/clean.py`), then ran both against the Hungary recording.

**How the feed signals a completed lap.** Worth writing down, because I guessed wrong first and
the probe returned nothing. `NumberOfLaps` and `LastLapTime` arrive *together* in one `TimingData`
message, and `NumberOfLaps` is the lap now being **started** — so the time belongs to
`NumberOfLaps - 1`:

    {'NumberOfLaps': 2, 'LastLapTime': '1:26.103'}   # lap 1 took 86.103s
    {'NumberOfLaps': 3, 'LastLapTime': '1:25.307'}   # lap 2 took 85.307s

The 2026 grid also does not use the numbers I assumed — Norris is #1, not #4. Always read the
`DriverList` rather than hardcoding.

**Result: 881 clean laps of 1,405 (62.7%).** The exclusion counts are what convinced me the filter
is right, more than the headline number:

| Reason | Count | Cross-check |
|---|---|---|
| Traffic (<2.0 s behind) | 429 | Hungaroring, 22 cars, DRS trains — expected to dominate |
| Entered pits | 92 | 47 stops recorded, so ~2 laps affected per stop ✓ |
| Left pits | 45 | ≈ one per stop ✓ |
| Neutralised | 34 | the lap-56 VSC ✓ |
| Lap 1 | 22 | exactly the grid size ✓ |
| Implausible | 2 | the cool-down and garage laps ✓ |

**Bug caught by a sanity check, not a test.** The out-lap rule was `tyre_age <= 1`, which also
discarded the first *flying* lap of every stint — a real racing lap, and the most useful one for
pinning the intercept of a degradation curve. Cost: 38 usable laps in one race. Now `== 0`, with a
regression test.

**The signal is there.** Median lap time by tyre age on the hard, clean laps only:

    age  0-4   5-9  10-14  15-19  20-24  25-29  30-34  40-44
        84.85 85.32  85.60  85.78  86.04  86.03  86.32  87.90

Monotonic, which is what degradation should look like.

**But do not read the raw slopes as tyre degradation yet.** Crude fits give SOF +0.060, MED +0.026,
HAR +0.051 s/lap — and medium's *absolute* times (86.9–88.2 s) sit above both other compounds,
which is nonsense for a mid-range tyre. The explanation is fuel: mediums ran early on a heavy car,
hards ran late on a light one. Fuel burn is worth roughly −0.05 s/lap, the same order as the effect
being measured, and it is currently pushing in the opposite direction. So these numbers are
confounded and every one of them understates true degradation.

That is the next job: fuel correction, then per-compound fits with circuit priors. The filter was
the prerequisite; the decomposition is what makes the output mean anything.

Also: `slots=True` on a dataclass replaces class attributes with descriptors, so
`CleanLapConfig.traffic_threshold` is a `member_descriptor`, not `2.0`. Read defaults off an
instance. The tests passed while the CLI crashed.

---

## 2026-07-26 — First full race captured and parsed

Recorded the Hungarian Grand Prix unattended and folded it through the Phase 1 pipeline. This is
the first time the engine has seen a real race rather than a synthetic fixture.

**The capture:** 11.9 MB, 76,979 events across 17 topics, from a single unbroken 157-minute
connection (13:30–16:07). The race ran 14:00–16:00, so the whole thing is inside one session with
buffer either side. `TimingData` dominates at 69,710 events — 91% of the feed.

**What the reducer got right, unprompted:**

- Final classification at lap 70/70: Norris from Verstappen (+15.080) and Antonelli
- Lapped cars correctly marked (`1L`, `2L`), Piastri correctly flagged retired
- 47 pit stops across the field, three compounds, stint transitions tracked per car
- Track status timeline including the VSC deployed on lap 56 and ending on lap 57
- Weather: 31.3 °C air, 47.0 °C track, no rain

Folding all 76,979 events takes 5.5 s — roughly 14k events/sec, single-threaded and unoptimised.
That is comfortably inside any sane live budget, so the simulation, not the ingest, will be the
thing to optimise later.

**Bug this surfaced: 2026 has 22 cars, not 20.** The CLI hardcoded a 20-row limit, silently
truncating Pérez and Bottas in the Cadillacs. Nothing errored — the screen just looked complete
and wasn't. A good reminder that the dangerous failures in this project are the plausible-looking
ones, which is the same reason the delta-merge code is the most heavily tested module here.

**The supervisor's backoff earned its keep.** When the session ended at 16:07 the feed kept
accepting connections but returned only a ~92 KB snapshot. The idle detection caught it and
stepped 30s → 60s → 120s → 240s → 300s, so the hour after the race cost 12 reconnects instead of
roughly 40. Worth having built the day before.

**Preview of Phase 2.** Yesterday's qualifying snapshot already showed why clean-lap filtering is
the first real job: Piastri's "last lap" was 5:48 (a cool-down lap) and Gasly's was 20:23 (sitting
in the garage after Q1 elimination). Both are faithfully parsed and both would wreck a degradation
fit. The race adds more of the same — in-laps, out-laps, VSC laps, and traffic-bound laps all need
excluding before anything can be fitted.

Next: the clean-lap filter, then per-compound degradation with circuit priors.
