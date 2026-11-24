import { Chip, statusTone, type ChipTone } from './ui';
import { humanize } from '../utils/humanize';
import type { UpgradeStatus, UpgradeStep } from '../services/upgradeTypes';

/**
 * The status chip and step log of an upgrade request, shared by Version
 * Control (one instance) and the regional console's Operations (the host's
 * queue for its members), which report the same step shape.
 */

const STATUS_WORDS: Record<UpgradeStatus, { label: string; tone: ChipTone }> = {
    pending_approval: { label: 'Waiting for approval', tone: 'warning' },
    approved: { label: 'Approved, waiting for the updater', tone: 'info' },
    claimed: { label: 'Starting', tone: 'warning' },
    running: { label: 'Running', tone: 'warning' },
    succeeded: { label: 'Succeeded', tone: 'success' },
    failed: { label: 'Failed', tone: 'danger' },
    rolled_back: { label: 'Rolled back', tone: 'danger' },
    needs_approval: { label: 'On hold: destructive migration', tone: 'warning' },
    cancelled: { label: 'Cancelled', tone: 'neutral' },
    refused: { label: 'Refused', tone: 'danger' },
};

export function statusLabel(status: string): string {
    return STATUS_WORDS[status as UpgradeStatus]?.label ?? humanize(status);
}

export function RequestStatusChip({ status }: { status: UpgradeStatus | string }) {
    const s = STATUS_WORDS[status as UpgradeStatus] ?? { label: humanize(status), tone: statusTone(status) };
    return <Chip tone={s.tone}>{s.label}</Chip>;
}

export function StepList({ steps, live, label = 'Updater steps' }: { steps: UpgradeStep[] | null | undefined; live?: boolean; label?: string }) {
    if (!steps || steps.length === 0) {
        return <p className="text-xs text-white/50">{live ? 'Waiting for the updater to report its first step…' : 'No steps were reported.'}</p>;
    }
    return (
        <ol className="space-y-1.5" aria-label={label}>
            {steps.map((s, i) => (
                <li key={`${s.step}-${i}`} className="flex items-start gap-2 text-xs">
                    <Chip tone={statusTone(s.status === 'ok' ? 'succeeded' : s.status)}>{humanize(s.status)}</Chip>
                    <div className="min-w-0">
                        <span className="font-medium text-white/85">{humanize(s.step)}</span>
                        {s.at && <span className="text-white/40 ml-2">{new Date(s.at).toLocaleTimeString()}</span>}
                        {s.detail && <p className="text-white/55 break-words whitespace-pre-line mt-0.5">{s.detail}</p>}
                    </div>
                </li>
            ))}
        </ol>
    );
}
