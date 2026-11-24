// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

/**
 * The admin console in the regional role (REGIONAL_ROLE=host, read from
 * GET /api/system/config): exactly Members, Operations, Agreements, Front door,
 * Users, Branding and Health. Any other role, or none, is the usual console.
 */

window.scrollTo = (() => {}) as typeof window.scrollTo;
Element.prototype.scrollTo = (() => {}) as typeof Element.prototype.scrollTo;

const state = vi.hoisted(() => ({ config: {} as Record<string, unknown> }));

vi.mock('../services/api', () => {
    const fns: Record<string, unknown> = {};
    const api: any = new Proxy({}, {
        get: (_t, prop: string) => {
            if (prop === 'then') return undefined;
            if (!fns[prop]) {
                fns[prop] = prop === 'getSystemConfig'
                    ? vi.fn(async () => state.config)
                    : prop === 'getSetupState'
                        ? vi.fn(async () => ({ completed: true }))
                        : vi.fn(() => new Promise(() => {}));
            }
            return fns[prop];
        },
    });
    return { default: api, api };
});

// Stable objects: the console re-reads settings in an effect keyed on identity.
const ctx = vi.hoisted(() => ({
    auth: { user: { id: 1, username: 'admin', role: 'admin', full_name: 'Admin' }, logout: () => {}, isAuthenticated: true, isLoading: false },
    settings: { settings: { township_name: 'Console', modules: {} }, refreshSettings: async () => {} },
}));
vi.mock('../context/AuthContext', () => ({ useAuth: () => ctx.auth }));
vi.mock('../context/SettingsContext', () => ({ useSettings: () => ctx.settings }));
const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../components/DialogProvider', () => ({ useDialog: () => dialog }));
vi.mock('../components/VersionSwitcher', () => ({ default: () => null }));
vi.mock('../components/StayInformed', () => ({ default: () => null }));

import { resetRegionalRoleForTests } from '../hooks/useRegionalRole';

async function sidebarTabs(): Promise<string[]> {
    const nav = await screen.findByRole('navigation', { name: 'Admin configuration' });
    // Open every group, then read the items inside them.
    const groups = () => within(nav).getAllByRole('button').filter(b => b.hasAttribute('aria-expanded'));
    for (const g of groups()) {
        if (g.getAttribute('aria-expanded') === 'false') await userEvent.click(g);
    }
    await waitFor(() => groups().forEach(g => expect(g.getAttribute('aria-expanded')).toBe('true')));
    return groups().flatMap(g => {
        const panel = document.getElementById(g.getAttribute('aria-controls')!);
        return panel ? within(panel).getAllByRole('button').map(b => b.textContent?.trim() || '') : [];
    });
}

async function mount() {
    const { default: AdminConsole } = await import('./AdminConsole');
    render(<MemoryRouter><AdminConsole /></MemoryRouter>);
}

beforeEach(() => {
    resetRegionalRoleForTests();
    try { localStorage.clear(); } catch { /* ignore */ }
    window.location.hash = '';
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('AdminConsole regional role', () => {
    it('shows exactly the seven console tabs in host role, starting on Members', async () => {
        state.config = { regional_role: 'host' };
        await mount();
        await screen.findByRole('button', { name: 'Agreements' });
        expect(await sidebarTabs()).toEqual(['Members', 'Operations', 'Agreements', 'Front door', 'Users', 'Branding', 'Health']);
        expect(screen.getByRole('button', { name: 'Members' }).getAttribute('aria-current')).toBe('page');
        expect(screen.queryByRole('button', { name: /Staff Dashboard/ })).toBeNull();
    });

    it.each([
        ['absent', {}],
        ['standalone', { regional_role: 'standalone' }],
        ['member', { regional_role: 'member' }],
    ])('shows the usual tabs when the role is %s', async (_name, config) => {
        state.config = config;
        await mount();
        // Let the role request settle before reading the sidebar.
        await new Promise(r => setTimeout(r, 0));
        expect(await sidebarTabs()).toEqual([
            'Branding', 'Setup & Integration', 'Users', 'Departments', 'Service Categories',
            'System Settings', 'System Health', 'Compliance',
        ]);
        expect(screen.getByRole('button', { name: /Staff Dashboard/ })).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Operations' })).toBeNull();
    });

    it.each([
        ['member', { regional_role: 'member' }],
        ['absent', {}],
    ])('ignores an #operations link outside the host role (%s)', async (_name, config) => {
        state.config = config;
        window.location.hash = '#operations';
        await mount();
        await new Promise(r => setTimeout(r, 0));
        expect(screen.getByRole('button', { name: 'Branding' }).getAttribute('aria-current')).toBe('page');
        expect(screen.queryByRole('heading', { name: 'Operations' })).toBeNull();
    });

    it.each([
        ['member', { regional_role: 'member' }, true],
        ['standalone', { regional_role: 'standalone' }, false],
        ['absent', {}, false],
    ])('offers the regional partnership on Setup & Integration only as a member (%s)', async (_name, config, shown) => {
        state.config = config;
        window.location.hash = '#integration';
        await mount();
        await screen.findByRole('button', { name: /Open311 API keys/ });
        await new Promise(r => setTimeout(r, 0));
        if (shown) {
            expect(await screen.findByRole('button', { name: /Regional partnership/ })).toBeTruthy();
        } else {
            expect(screen.queryByRole('button', { name: /Regional partnership/ })).toBeNull();
        }
    });
});

