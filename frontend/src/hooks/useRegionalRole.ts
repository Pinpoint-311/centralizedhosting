import { useEffect, useState } from 'react';
import { api } from '../services/api';
import type { RegionalRole } from '../types';

/**
 * REGIONAL_ROLE, from the public `GET /api/system/config`.
 *
 * `host` makes this instance the regional console: no resident portal, and an
 * admin console with the regional tabs only. Anything else, the field absent,
 * or a failed request means standalone, so an ordinary instance behaves exactly
 * as it always has.
 *
 * Fetched once per page load and shared. The last answer is remembered in this
 * browser so a console reload can hold the portal back before the answer
 * arrives; only `host` is ever remembered.
 */

const STORAGE_KEY = 'pinpoint311.regional-role';

let cached: RegionalRole | null = null;
let pending: Promise<RegionalRole> | null = null;

function normalise(value: unknown): RegionalRole {
    return value === 'host' || value === 'member' ? value : 'standalone';
}

function remember(role: RegionalRole) {
    try {
        if (role === 'host') localStorage.setItem(STORAGE_KEY, 'host');
        else localStorage.removeItem(STORAGE_KEY);
    } catch { /* storage blocked: nothing to remember */ }
}

/** The role this browser saw last time, before the request answers. */
export function rememberedRegionalRole(): RegionalRole | null {
    try {
        return localStorage.getItem(STORAGE_KEY) === 'host' ? 'host' : null;
    } catch {
        return null;
    }
}

export function loadRegionalRole(): Promise<RegionalRole> {
    if (cached) return Promise.resolve(cached);
    if (!pending) {
        // Inside a then, so a synchronous throw is a failed request too.
        pending = Promise.resolve()
            .then(() => api.getSystemConfig())
            .then(cfg => normalise(cfg?.regional_role))
            .catch(() => 'standalone' as RegionalRole)
            .then(role => {
                cached = role;
                remember(role);
                return role;
            });
    }
    return pending;
}

/** For tests: forget the shared answer. */
export function resetRegionalRoleForTests() {
    cached = null;
    pending = null;
}

/** The role, or null while the first request is out. */
export function useRegionalRole(): RegionalRole | null {
    const [role, setRole] = useState<RegionalRole | null>(cached);
    useEffect(() => {
        if (cached) { setRole(cached); return; }
        let alive = true;
        loadRegionalRole().then(r => { if (alive) setRole(r); });
        return () => { alive = false; };
    }, []);
    return role;
}
