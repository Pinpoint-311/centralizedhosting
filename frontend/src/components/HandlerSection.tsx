import type { ReactNode } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { Landmark } from 'lucide-react';

/**
 * Regional front door: the categories at a spot, one panel per agency that
 * handles them (the town, then the county). Same glass-and-colour treatment
 * as the "This falls within" card.
 */
const HEX = /^#[0-9a-fA-F]{6}$/;

export default function HandlerSection({ name, color, sealUrl, index = 0, children }: {
    name: string;
    color?: string | null;
    sealUrl?: string | null;
    index?: number;
    children: ReactNode;
}) {
    const reduce = useReducedMotion();
    const c = color && HEX.test(color) ? color : '#6366f1';
    return (
        <motion.section
            aria-label={`Handled by ${name}`}
            data-testid="handler-section"
            initial={reduce ? false : { opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.08 * index, type: 'spring', damping: 24, stiffness: 260 }}
            className="relative overflow-hidden rounded-3xl border border-white/[0.12] bg-white/[0.04] shadow-xl backdrop-blur-md"
            style={{ backgroundImage: `linear-gradient(160deg, ${c}26 0%, ${c}0a 30%, transparent 60%)` }}
        >
            <div
                className="pointer-events-none absolute inset-x-0 top-0 h-px"
                style={{ background: `linear-gradient(90deg, transparent, ${c}, transparent)` }}
                aria-hidden="true"
            />
            <header className="relative flex flex-col items-center gap-2 px-4 pt-5 text-center sm:px-6 sm:pt-6">
                <span
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white/10"
                    style={{ border: `1px solid ${c}80`, boxShadow: `0 10px 24px -12px ${c}` }}
                    aria-hidden="true"
                >
                    {sealUrl
                        ? <img src={sealUrl} alt="" className="h-7 w-7 object-contain" />
                        : <Landmark className="h-5 w-5 text-white" />}
                </span>
                <div className="min-w-0">
                    <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-white/55">Handled by</p>
                    <h3 className="font-semibold text-white [overflow-wrap:anywhere]">{name}</h3>
                </div>
            </header>
            <div className="relative p-4 sm:p-6">{children}</div>
        </motion.section>
    );
}
