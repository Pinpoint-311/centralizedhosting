import { motion, useReducedMotion } from 'framer-motion';
import { ArrowRightLeft, MapPinOff } from 'lucide-react';

/**
 * A short notice about the spot the resident chose on a regional front door:
 * the pin moved into another place, or it is outside the service area.
 *
 * Same glass card and colour-wash treatment as WithinTownCard, so a change of
 * place reads as part of the flow rather than as an error.
 */
export interface SpotNoticeProps {
    tone: 'moved' | 'outside';
    title: string;
    body?: string;
}

export default function SpotNotice({ tone, title, body }: SpotNoticeProps) {
    const reduce = useReducedMotion();
    const color = tone === 'outside' ? '#f43f5e' : '#f59e0b';
    const Icon = tone === 'outside' ? MapPinOff : ArrowRightLeft;
    return (
        <motion.div
            key={`${tone}:${title}`}
            role="status"
            data-testid="spot-notice"
            initial={reduce ? false : { opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ type: 'spring', damping: 24, stiffness: 280 }}
            className="relative overflow-hidden rounded-2xl border border-white/[0.14] bg-white/[0.06] shadow-lg backdrop-blur-md"
            style={{ backgroundImage: `linear-gradient(135deg, ${color}33 0%, ${color}10 45%, transparent 75%)` }}
        >
            <div
                className="pointer-events-none absolute inset-x-0 top-0 h-px"
                style={{ background: `linear-gradient(90deg, transparent, ${color}, transparent)` }}
                aria-hidden="true"
            />
            <div className="relative flex items-start gap-3 p-4">
                <span
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white/10"
                    style={{ border: `1px solid ${color}80` }}
                    aria-hidden="true"
                >
                    <Icon className="h-5 w-5 text-white" />
                </span>
                <div className="min-w-0 pt-0.5">
                    <p className="font-semibold text-white [overflow-wrap:anywhere]">{title}</p>
                    {body && <p className="mt-0.5 text-sm text-white/70">{body}</p>}
                </div>
            </div>
        </motion.div>
    );
}
