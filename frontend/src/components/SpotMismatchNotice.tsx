import { motion } from 'framer-motion';
import { Globe, Landmark, Mail, MapPin, MapPinOff, Phone } from 'lucide-react';
import type { ServiceDefinition } from '../types';
import { categoryIconFor } from './categoryIcons';

/**
 * Regional front door: the pin on the form is somewhere the chosen category
 * can't be reported. Shown under the map, like a road redirect: the form and
 * the map stay, and moving the pin or picking another category clears it.
 */
export type SpotMismatchKind = 'not_offered' | 'non_member' | 'outside';

export interface SpotMismatchContact { name?: string | null; phone?: string | null; email?: string | null; url?: string | null }

export interface SpotMismatchNoticeProps {
    kind: SpotMismatchKind;
    placeName?: string | null;
    serviceName: string;
    /** The service area, for "outside": e.g. "Mercer County". */
    areaName?: string | null;
    /** What can be reported at this spot instead. */
    services: ServiceDefinition[];
    contacts: SpotMismatchContact[];
    onChoose: (service: ServiceDefinition) => void;
}

const safeUrl = (u?: string | null) => (u && /^https?:\/\//i.test(u) ? u : null);
const host = (u: string) => { try { return new URL(u).host.replace(/^www\./, ''); } catch { return u; } };

export default function SpotMismatchNotice({
    kind, placeName, serviceName, areaName, services, contacts, onChoose,
}: SpotMismatchNoticeProps) {
    const place = placeName || 'This location';
    const heading = kind === 'not_offered' ? `"${serviceName}" is not included in ${place}'s online reporting`
        : kind === 'non_member' ? `${place} does not participate in online reporting here`
            : `This location is outside ${areaName || 'the service area'}`;
    const Icon = kind === 'outside' ? MapPinOff : Landmark;
    const reachable = contacts.filter((c) => c.phone || c.email || safeUrl(c.url));

    return (
        <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.25, ease: 'easeOut' }}
            data-testid="spot-mismatch"
            className="relative overflow-hidden rounded-3xl border border-white/[0.14] bg-white/[0.06] bg-gradient-to-br from-amber-400/[0.10] via-transparent to-transparent shadow-xl"
        >
            <div
                className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-amber-200/70 to-transparent"
                aria-hidden="true"
            />
            <div
                className="pointer-events-none absolute -top-20 -left-10 w-64 h-40 rounded-full bg-amber-400/15 blur-3xl"
                aria-hidden="true"
            />

            <div className="relative p-6 sm:p-7">
                <div className="flex items-start gap-4">
                    <span className="w-11 h-11 rounded-2xl bg-amber-400/20 border border-amber-300/35 flex items-center justify-center shrink-0">
                        <Icon className="w-5 h-5 text-amber-200" aria-hidden="true" />
                    </span>
                    <div className="min-w-0 flex-1">
                        <p className="text-[11px] uppercase tracking-[0.14em] text-amber-200/90 font-bold">
                            Not available at this location
                        </p>
                        <h3 className="text-lg sm:text-xl font-semibold text-white mt-1 leading-snug [overflow-wrap:anywhere]">
                            {heading}
                        </h3>
                    </div>
                </div>

                {kind !== 'outside' && services.length > 0 && (
                    <div className="mt-5">
                        <p className="text-[11px] uppercase tracking-wider text-white/55 font-semibold mb-2.5">
                            {kind === 'non_member' ? 'You can report these here' : 'Choose a category for this location'}
                        </p>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                            {services.map((s) => {
                                const SIcon = categoryIconFor(s.icon);
                                return (
                                    <button
                                        key={s.service_code}
                                        type="button"
                                        onClick={() => onChoose(s)}
                                        className="flex items-center gap-2.5 rounded-2xl border border-white/[0.12] bg-white/[0.06] px-3 py-2.5 text-left text-sm font-medium text-white transition-colors hover:bg-white/[0.12] hover:border-white/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/60"
                                    >
                                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/10" aria-hidden="true">
                                            <SIcon className="h-4 w-4 text-white/90" />
                                        </span>
                                        <span className="min-w-0 break-words">{s.service_name}</span>
                                    </button>
                                );
                            })}
                        </div>
                    </div>
                )}

                {reachable.length > 0 && (
                    <div className="mt-5" data-testid="spot-mismatch-contacts">
                        <p className="text-[11px] uppercase tracking-wider text-white/55 font-semibold mb-2.5">
                            {kind === 'non_member' ? 'You can still reach them here' : `Contact ${place}`}
                        </p>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            {reachable.flatMap((c, i) => {
                                const url = safeUrl(c.url);
                                return [
                                    c.phone && <Contact key={`${i}p`} href={`tel:${c.phone.replace(/[^\d+]/g, '')}`} icon={<Phone className="h-4 w-4" />} text={c.phone} />,
                                    c.email && <Contact key={`${i}e`} href={`mailto:${c.email}`} icon={<Mail className="h-4 w-4" />} text={c.email} />,
                                    url && <Contact key={`${i}u`} href={url} external icon={<Globe className="h-4 w-4" />} text={host(url)} />,
                                ].filter(Boolean);
                            })}
                        </div>
                    </div>
                )}

                <div className="mt-5 flex items-start gap-2.5 rounded-2xl bg-white/[0.07] border border-white/[0.12] px-4 py-3">
                    <MapPin className="w-4 h-4 text-white/40 mt-0.5 shrink-0" aria-hidden="true" />
                    <p className="text-sm text-white/70 leading-relaxed">
                        {kind === 'outside' ? 'Move the pin inside the outlined area.' : 'Wrong spot? Move the pin.'}
                    </p>
                </div>
            </div>
        </motion.div>
    );
}

function Contact({ href, icon, text, external }: { href: string; icon: React.ReactNode; text: string; external?: boolean }) {
    return (
        <a
            href={href}
            {...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
            className="flex items-center gap-2.5 rounded-2xl border border-white/[0.12] bg-white/[0.06] px-3.5 py-3 text-white/90 transition-colors hover:bg-white/[0.12] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/60"
        >
            <span className="text-amber-200" aria-hidden="true">{icon}</span>
            <span className="min-w-0 [overflow-wrap:anywhere]">{text}</span>
        </a>
    );
}
