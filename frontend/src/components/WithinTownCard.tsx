import { motion, useReducedMotion } from 'framer-motion';
import { CheckCircle2, Landmark, MapPin } from 'lucide-react';

/**
 * "This falls within <Town>" -- shown on a regional front door once the
 * resident has put a pin down, before they choose what the problem is.
 *
 * Same glass card as the rest of the portal, washed with the town's own
 * colour, with the town's seal when it has one. It names the place, not who
 * will handle the report: that is decided when the report is filed.
 */
export interface WithinTownPlace {
    name: string;
    color?: string | null;
    seal_url?: string | null;
}

const HEX = /^#[0-9a-fA-F]{6}$/;

export default function WithinTownCard({ place, movedFrom }: { place: WithinTownPlace; movedFrom?: string | null }) {
    const reduce = useReducedMotion();
    const color = place.color && HEX.test(place.color) ? place.color : '#6366f1';

    return (
        <motion.section
            /* Keyed by the town, so moving the pin into another one replays
               the entrance and the change is noticed. */
            key={place.name}
            data-testid="within-town-card"
            aria-labelledby="within-town-name"
            initial={reduce ? false : { opacity: 0, y: 16, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ type: 'spring', damping: 22, stiffness: 260 }}
            className="relative overflow-hidden rounded-3xl border border-white/[0.14] bg-white/[0.06] shadow-xl backdrop-blur-md"
            style={{ backgroundImage: `linear-gradient(135deg, ${color}40 0%, ${color}14 38%, transparent 70%)` }}
        >
            <div
                className="pointer-events-none absolute inset-x-0 top-0 h-px"
                style={{ background: `linear-gradient(90deg, transparent, ${color}, transparent)` }}
                aria-hidden="true"
            />
            {/* A soft glow in the town's colour behind the seal. */}
            <div
                className="pointer-events-none absolute -left-10 -top-10 h-40 w-40 rounded-full blur-3xl opacity-40"
                style={{ background: color }}
                aria-hidden="true"
            />
            <div className="relative flex items-center gap-4 p-5 sm:p-6">
                <motion.div
                    initial={reduce ? false : { scale: 0.6, rotate: -10, opacity: 0 }}
                    animate={{ scale: 1, rotate: 0, opacity: 1 }}
                    transition={{ delay: 0.08, type: 'spring', damping: 14, stiffness: 240 }}
                    className="flex h-14 w-14 sm:h-16 sm:w-16 shrink-0 items-center justify-center rounded-2xl bg-white/10"
                    style={{ border: `1px solid ${color}80`, boxShadow: `0 12px 32px -12px ${color}` }}
                >
                    {place.seal_url ? (
                        <img src={place.seal_url} alt="" className="h-11 w-11 sm:h-12 sm:w-12 object-contain" />
                    ) : (
                        <Landmark className="h-7 w-7 text-white" aria-hidden="true" />
                    )}
                </motion.div>
                <div className="min-w-0 flex-1">
                    <p className="text-[11px] uppercase tracking-[0.18em] font-semibold text-white/60">
                        This falls within
                    </p>
                    <h2
                        id="within-town-name"
                        className="text-2xl sm:text-3xl font-bold text-white tracking-tight [overflow-wrap:anywhere]"
                    >
                        {place.name}
                    </h2>
                    {movedFrom && movedFrom !== place.name && (
                        <motion.p
                            initial={reduce ? false : { opacity: 0, x: -6 }}
                            animate={{ opacity: 1, x: 0 }}
                            transition={{ delay: 0.15 }}
                            data-testid="moved-from"
                            className="mt-1 text-xs text-white/60 [overflow-wrap:anywhere]"
                        >
                            Moved from {movedFrom}
                        </motion.p>
                    )}
                </div>
                <CheckCircle2 className="h-6 w-6 shrink-0 text-emerald-300" aria-hidden="true" />
            </div>
        </motion.section>
    );
}

/**
 * The same place, small: shown on the form under the problem's name, so the
 * resident always sees which town the pin is in. Keyed by the town, so a pin
 * moved into another one animates the change.
 */
export function TownChip({ place }: { place: WithinTownPlace }) {
    const reduce = useReducedMotion();
    const color = place.color && HEX.test(place.color) ? place.color : '#6366f1';
    return (
        <motion.span
            key={place.name}
            data-testid="town-chip"
            initial={reduce ? false : { opacity: 0, scale: 0.9, y: 4 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            transition={{ type: 'spring', damping: 20, stiffness: 300 }}
            className="mt-1.5 inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium text-white/90"
            style={{ borderColor: `${color}99`, background: `linear-gradient(90deg, ${color}40, ${color}14)` }}
        >
            <MapPin className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span className="truncate">{place.name}</span>
        </motion.span>
    );
}
