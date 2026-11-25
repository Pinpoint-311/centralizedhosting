import { motion, useReducedMotion } from 'framer-motion';
import { ExternalLink, Landmark } from 'lucide-react';
import type { ExternalForm, ServiceDefinition } from '../types';
import { safeHttpsUrl } from '../utils/safeUrl';

/**
 * Regional front door only: the last step for a category the town takes on
 * another system's own form (SeeClickFix). The front door cannot file these
 * itself, so the town's form is embedded here with the category and the pin
 * already chosen, under a header in the same glass style as WithinTownCard.
 */
export interface ExternalFormStepProps {
    form: ExternalForm;
    lat: number;
    lng: number;
    townName: string;
    color?: string | null;
    sealUrl?: string | null;
}

const HEX = /^#[0-9a-fA-F]{6}$/;

/** Whether a front door sent this category as finished on another system's form. */
export function isExternalFormService(service: Pick<ServiceDefinition, 'routing_mode'>): boolean {
    return (service.routing_mode as string | undefined) === 'external_form';
}

/** The template with the pin filled in, or null unless it is an https link. */
export function fillFormUrl(template: string | undefined, lat: number, lng: number): string | null {
    if (!template || !Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    const url = template
        .split('{lat}').join(lat.toFixed(6))
        .split('{lng}').join(lng.toFixed(6));
    return safeHttpsUrl(url);
}

export default function ExternalFormStep({ form, lat, lng, townName, color, sealUrl }: ExternalFormStepProps) {
    const reduce = useReducedMotion();
    const tint = color && HEX.test(color) ? color : '#6366f1';
    const src = fillFormUrl(form.url_template, lat, lng);
    const openUrl = fillFormUrl(form.open_url_template, lat, lng) ?? src;
    if (!src) return null;

    return (
        <section data-testid="external-form-step" aria-labelledby="external-form-title" className="space-y-4">
            <motion.div
                initial={reduce ? false : { opacity: 0, y: 12, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={{ type: 'spring', damping: 22, stiffness: 260 }}
                className="relative overflow-hidden rounded-3xl border border-white/[0.14] bg-white/[0.06] shadow-xl backdrop-blur-md"
                style={{ backgroundImage: `linear-gradient(135deg, ${tint}40 0%, ${tint}14 38%, transparent 70%)` }}
            >
                <div
                    className="pointer-events-none absolute inset-x-0 top-0 h-px"
                    style={{ background: `linear-gradient(90deg, transparent, ${tint}, transparent)` }}
                    aria-hidden="true"
                />
                <div className="relative flex flex-wrap items-center gap-4 p-5 sm:p-6">
                    <div
                        className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-white/10"
                        style={{ border: `1px solid ${tint}80`, boxShadow: `0 12px 32px -12px ${tint}` }}
                    >
                        {sealUrl ? (
                            <img src={sealUrl} alt="" className="h-9 w-9 object-contain" />
                        ) : (
                            <Landmark className="h-6 w-6 text-white" aria-hidden="true" />
                        )}
                    </div>
                    <div className="min-w-[10rem] flex-1">
                        {form.provider_name && (
                            <p className="text-[11px] uppercase tracking-[0.18em] font-semibold text-white/60">
                                {form.provider_name}
                            </p>
                        )}
                        <h2
                            id="external-form-title"
                            className="text-xl sm:text-2xl font-bold text-white tracking-tight break-words"
                        >
                            Finish on {townName}'s form
                        </h2>
                    </div>
                    {openUrl && (
                        <a
                            href={openUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn-outline btn-outline-md w-full justify-center sm:w-auto sm:shrink-0"
                            data-testid="external-form-open"
                        >
                            <ExternalLink className="h-4 w-4" aria-hidden="true" />
                            <span>Open in new tab</span>
                        </a>
                    )}
                </div>
            </motion.div>

            <div className="overflow-hidden rounded-3xl border border-white/[0.14] bg-white shadow-xl">
                <iframe
                    src={src}
                    title={`${townName} report form`}
                    className="block w-full h-[80vh] min-h-[560px] max-h-[1100px]"
                    sandbox="allow-scripts allow-forms allow-same-origin allow-popups"
                    referrerPolicy="strict-origin-when-cross-origin"
                />
            </div>
        </section>
    );
}
