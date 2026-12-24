import { createChart, ColorType, LineStyle, type IChartApi } from 'lightweight-charts'
import { useEffect, useRef } from 'react'
import type { Snapshot } from '../api/types'
import { Empty } from './ui'

/**
 * Equity against SPY, both rebased to 100 at the first snapshot.
 *
 * Rebasing is the honest comparison: the account starts at $100,000 and SPY
 * at ~$500, so plotting raw values would make the benchmark invisible. The
 * question this chart answers is "did it beat holding the index", and that is
 * a question about relative change.
 */
export default function EquityCurve({ snapshots }: { snapshots: Snapshot[] }) {
  const container = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)

  useEffect(() => {
    if (!container.current || snapshots.length === 0) return

    const instance = createChart(container.current, {
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: '#94a3b8',
        fontFamily: 'inherit',
      },
      grid: {
        vertLines: { color: 'rgba(148,163,184,0.08)' },
        horzLines: { color: 'rgba(148,163,184,0.08)' },
      },
      rightPriceScale: { borderColor: 'rgba(148,163,184,0.2)' },
      timeScale: { borderColor: 'rgba(148,163,184,0.2)', fixLeftEdge: true },
      crosshair: { horzLine: { style: LineStyle.Dotted }, vertLine: { style: LineStyle.Dotted } },
      height: 300,
      autoSize: true,
    })
    chart.current = instance

    const baseEquity = Number(snapshots[0].equity)
    const firstSpy = snapshots.find((row) => row.spy_close)?.spy_close
    const baseSpy = firstSpy ? Number(firstSpy) : null

    const equitySeries = instance.addAreaSeries({
      lineColor: '#38bdf8',
      topColor: 'rgba(56,189,248,0.25)',
      bottomColor: 'rgba(56,189,248,0.02)',
      lineWidth: 2,
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
      title: 'Account',
    })
    equitySeries.setData(
      snapshots.map((row) => ({
        time: row.date,
        value: baseEquity ? (Number(row.equity) / baseEquity) * 100 : 100,
      })),
    )

    if (baseSpy) {
      const benchmark = instance.addLineSeries({
        color: '#94a3b8',
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
        title: 'SPY',
      })
      benchmark.setData(
        snapshots
          .filter((row) => row.spy_close)
          .map((row) => ({ time: row.date, value: (Number(row.spy_close) / baseSpy) * 100 })),
      )
    }

    instance.timeScale().fitContent()
    return () => {
      instance.remove()
      chart.current = null
    }
  }, [snapshots])

  if (snapshots.length === 0) {
    return <Empty>No end-of-day snapshots yet — the curve appears after the first close.</Empty>
  }

  return (
    <div>
      <div ref={container} className="h-[300px] w-full" />
      <p className="mt-2 text-xs text-slate-500">
        Both lines rebased to 100 at {snapshots[0].date}. Dashed line is SPY.
      </p>
    </div>
  )
}
