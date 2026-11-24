// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

/**
 * Users > an optional end date (users.expires_at,
 * docs/design/regional-operations.md): on the add and edit forms, and as a
 * badge in the list. Any role, not only the regional console.
 */

window.scrollTo = (() => {}) as typeof window.scrollTo;
Element.prototype.scrollTo = (() => {}) as typeof Element.prototype.scrollTo;

const future = new Date('2099-03-15T23:59:59').toISOString();
const past = new Date('2020-01-10T23:59:59').toISOString();

const state = vi.hoisted(() => ({ users: [] as unknown[] }));

const fns = vi.hoisted(() => ({} as Record<string, ReturnType<typeof vi.fn>>));
vi.mock('../services/api', () => {
    const api: any = new Proxy({}, {
        get: (_t, prop: string) => {
            if (prop === 'then') return undefined;
            if (!fns[prop]) {
                fns[prop] = prop === 'getSystemConfig' ? vi.fn(async () => ({}))
                    : prop === 'getSetupState' ? vi.fn(async () => ({ completed: true }))
                        : prop === 'getUsers' ? vi.fn(async () => state.users)
                            : prop === 'getDepartments' ? vi.fn(async () => [])
                                : prop === 'createUser' ? vi.fn(async (d: any) => ({ id: 9, ...d, invite: 'not_requested' }))
                                    : prop === 'updateUser' ? vi.fn(async (id: number, d: any) => ({ id, ...d }))
                                        : vi.fn(() => new Promise(() => {}));
            }
            return fns[prop];
        },
    });
    return { default: api, api };
});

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

const user = (over: Record<string, unknown>) => ({
    id: 2, username: 'sam', email: 'sam@example.org', full_name: 'Sam Support', role: 'staff',
    is_active: true, departments: [], expires_at: null, ...over,
});

async function mount() {
    const { default: AdminConsole } = await import('./AdminConsole');
    render(<MemoryRouter><AdminConsole /></MemoryRouter>);
}

beforeEach(() => {
    resetRegionalRoleForTests();
    window.location.hash = '#users';
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('AdminConsole users: end date', () => {
    it('badges accounts that end or have ended', async () => {
        state.users = [
            user({ id: 2, username: 'sam', full_name: 'Sam Support', expires_at: future }),
            user({ id: 3, username: 'old', full_name: 'Old Support', expires_at: past }),
            user({ id: 4, username: 'kim', full_name: 'Kim Clerk' }),
        ];
        await mount();
        await screen.findAllByText('Sam Support');
        // Mobile and desktop rows both render in jsdom.
        expect(screen.getAllByText(/^Ends .*2099/).length).toBeGreaterThan(0);
        expect(screen.getAllByText('Ended').length).toBeGreaterThan(0);
        expect(screen.getAllByText(/^Ends |^Ended$/)).toHaveLength(4);
    });

    it('sends the end date when adding a user, and nothing when left empty', async () => {
        state.users = [];
        await mount();
        await userEvent.click(await screen.findByRole('button', { name: /Add User/ }));
        const dlg = await screen.findByRole('dialog');
        await userEvent.type(within(dlg).getByLabelText(/Username/), 'sam');
        await userEvent.type(within(dlg).getByLabelText(/^Email/), 'sam@example.org');
        const end = within(dlg).getByLabelText('End date') as HTMLInputElement;
        expect(end.type).toBe('date');
        await userEvent.type(end, '2099-03-15');
        await userEvent.click(within(dlg).getByRole('button', { name: 'Create User' }));
        await waitFor(() => expect(fns.createUser).toHaveBeenCalled());
        const sent = fns.createUser.mock.calls[0][0];
        expect(new Date(sent.expires_at).getDate()).toBe(15);
        expect(new Date(sent.expires_at).getHours()).toBe(23);
    });

    it('edits and clears the end date, and leaves it alone when unchanged', async () => {
        state.users = [user({ expires_at: future })];
        await mount();
        await userEvent.click((await screen.findAllByRole('button', { name: 'Edit Sam Support' }))[0]);
        let dlg = await screen.findByRole('dialog');
        const end = within(dlg).getByLabelText('End date') as HTMLInputElement;
        expect(end.value).toBe('2099-03-15');
        await userEvent.click(within(dlg).getByRole('button', { name: 'Save Changes' }));
        await waitFor(() => expect(fns.updateUser).toHaveBeenCalledTimes(1));
        expect('expires_at' in fns.updateUser.mock.calls[0][1]).toBe(false);

        await userEvent.click((await screen.findAllByRole('button', { name: 'Edit Sam Support' }))[0]);
        dlg = await screen.findByRole('dialog');
        await userEvent.clear(within(dlg).getByLabelText('End date'));
        await userEvent.click(within(dlg).getByRole('button', { name: 'Save Changes' }));
        await waitFor(() => expect(fns.updateUser).toHaveBeenCalledTimes(2));
        expect(fns.updateUser.mock.calls[1][1].expires_at).toBeNull();
    });
});
