# Uncertainties

Open choices made without the owner's word. An entry goes once the owner confirms it.

## The usual speed is the median, not a slower percentile (2026-11-30)

A healthy machine runs the speed probe at two speeds about 2.2 times apart
(`docs/design.md`, "The usual speed is the median of the probes that weren't slow").

- Options: the median of a cell's probes; a slower percentile, such as the 75th; the
  slower of the two speeds, found by splitting the probes in two.
- Chosen: the median. The owner approved "median"; the brief review proposed the 75th
  percentile. The 2026-11-28 throttle read 0.18x against a median, and a slower
  reference moves a throttled probe toward the alert's 0.25x, where it would be missed.
- Against it: while the fast speed's share of a cell is near half, the median sits on
  either speed from one probe to the next, and against the fast one the slower reads
  about 0.45x, `slow` on the status line. Of the 212 probes in vCPU 0's idle cell
  from 2026-11-26 to 11-28, 55 were at the fast speed.

## A load with no usual time borrows its neighbour's (2026-11-30)

- Options: leave it unknown, as before; judge it against the nearest load bucket of
  its vCPU that has a usual time; pool every vCPU's probes of a bucket.
- Chosen: the nearest bucket's, the quieter first. Most cells never hold 20 probes, a
  throttled idle machine lands in one cron rarely visits, and healthy medians differ
  by 1.4x at most between buckets.
- Against it: under honest load a busier bucket judged by a quieter one's time reads
  up to 1.4x too slow until it has 20 probes of its own, and perf-promises discounts
  a run by that much. Pooling the vCPUs would fill the cells faster, but the per-vCPU
  cells are the owner's choice.
