import { Content } from './ChannelPage'

/** Expiry Break (owner, 23 Dec 2026: "ek alag algo banao ussi algo application me", "side bar me alag se"): its own page in the menu, its own
 * paper book (switch, trades, P&L) on Channel Break's breaks: only on the expiry day of the NIFTY weekly options, only with the run, today's
 * option 100 pts in the money, a stop that goes to the entry and then trails (app/channel_break.py, rule 8). PAPER only. */
export default function ExpiryBreakPage() {
  return (
    <div className="page">
      <Content book="expiry" />
    </div>
  )
}
