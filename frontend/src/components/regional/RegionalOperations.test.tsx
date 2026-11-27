// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalOperations: vi.fn(),
    getRegionalMembers: vi.fn(),
    createRegionalOperation: vi.fn(),
    approveRegionalOperation: vi.fn(),
    cancelRegionalOperation: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

const auth = vi.hoisted(() => ({ user: { id: 1, username: 'ana', email: 'ana@host.example', role: 'admin' } }));
vi.mock('../../context/AuthContext', () => ({ useAuth: () => auth }));

import RegionalOperations, { POLL_MS, describeOperation } from './RegionalOperations';

const members = [
    { id: 1, slug: 'alder', kind: 'member', display_name: 'Alder' },
    { id: 2, slug: 'birch', kind: 'member', display_name: 'Birch' },
    { id: 3, slug: 'cedar', kind: 'non_member', display_name: 'Cedar' },
];

function op(over: Record<string, unknown>) {
    return {
        id: 1, member_id: 1, kind: 'restart', tag: null, reason: null, status: 'succeeded',
        requested_by: 'ben', approved_by: null, claimed_at: null, lease_expires_at: null,
        finished_at: null, outcome: null, message: null, created_at: '2026-11-20T10:00:00Z',
        updated_at: null, steps: [], ...over,
    };
}

function sectionOf(title: string) {
    return screen.getByRole('region', { name: title });
}

beforeEach(() => {
    api.getRegionalMembers.mockResolvedValue(members);
    api.getRegionalOperations.mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.useRealTimers(); });

describe('RegionalOperations', () => {
    it('says what each operation does', () => {
        expect(describeOperation('upgrade', 'Alder', 'v1.9.1')).toBe('Upgrade Alder to v1.9.1');
        expect(describeOperation('rollback', 'Alder')).toBe('Roll back Alder');
        expect(describeOperation('restart', 'Alder')).toBe('Restart Alder');
        expect(describeOperation('recovery_link', 'Alder')).toBe('Send Alder a recovery link');
        expect(describeOperation('provision', 'Lakemoor')).toBe('Set up Lakemoor');
        expect(describeOperation('suspend', 'Lakemoor')).toBe('Suspend Lakemoor');
        expect(describeOperation('resume', 'Lakemoor')).toBe('Resume Lakemoor');
        expect(describeOperation('decommission', 'Lakemoor')).toBe('Decommission Lakemoor');
    });

    it('describes town lifecycle operations, names a new town from its payload, and shows the archive', async () => {
        api.getRegionalOperations.mockResolvedValue([
            op({ id: 8, member_id: 40, kind: 'provision', status: 'pending_approval',
                payload: { display_name: 'Lakemoor', slug: 'lakemoor', hostname: 'lakemoor.towns.example.org' } }),
            op({ id: 7, member_id: 2, kind: 'decommission', status: 'succeeded', approved_by: 'ana',
                archive: { ref: 'birch-20261120.ppa', kept_until: '2027-02-18' } }),
            op({ id: 6, member_id: 2, kind: 'suspend', status: 'succeeded', approved_by: 'ana' }),
        ]);
        render(<RegionalOperations />);
        const waiting = await screen.findByRole('region', { name: 'Needs approval' });
        expect(within(waiting).getByText('Set up Lakemoor')).toBeTruthy();
        expect(within(waiting).getByText('lakemoor.towns.example.org')).toBeTruthy();
        const history = sectionOf('History');
        expect(within(history).getByText('Decommission Birch')).toBeTruthy();
        expect(within(history).getByText('Suspend Birch')).toBeTruthy();
        expect(within(history).getByText(/^Archive kept until /).textContent).toContain('2027');
    });

    it('falls back to the retired member for the archive', async () => {
        api.getRegionalMembers.mockResolvedValue([...members,
            { id: 9, slug: 'elmstead', kind: 'non_member', display_name: 'Elmstead',
                hosting: { state: 'decommissioned', archive: { ref: 'elmstead.ppa', kept_until: '2027-03-01' } } }]);
        api.getRegionalOperations.mockResolvedValue([op({ id: 9, member_id: 9, kind: 'decommission', approved_by: 'ana' })]);
        render(<RegionalOperations />);
        expect(await screen.findByText('Decommission Elmstead')).toBeTruthy();
        expect((await screen.findByText(/^Archive kept until /)).textContent).toContain('2027');
    });

    it('opens on approvals, then in progress, then history', async () => {
        api.getRegionalOperations.mockResolvedValue([
            op({ id: 5, status: 'succeeded', kind: 'restart', member_id: 2, approved_by: 'ana', message: 'Restarted' }),
            op({ id: 4, status: 'running', kind: 'upgrade', tag: 'v1.9.1', approved_by: 'ana',
                steps: [{ step: 'backup', status: 'ok', detail: null, at: null }] }),
            op({ id: 3, status: 'pending_approval', kind: 'rollback', member_id: 2 }),
        ]);
        render(<RegionalOperations />);
        await screen.findByText('Roll back Birch');
        const headings = screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent);
        expect(headings).toEqual(['Needs approval', 'In progress', 'History']);
        expect(within(sectionOf('Needs approval')).getByText('Roll back Birch')).toBeTruthy();
        const running = sectionOf('In progress');
        expect(within(running).getByText('Upgrade Alder to v1.9.1')).toBeTruthy();
        // Live steps without expanding.
        expect(within(running).getByRole('list', { name: 'Steps: Upgrade Alder to v1.9.1' })).toBeTruthy();
        const history = sectionOf('History');
        expect(within(history).getByText('Restarted')).toBeTruthy();
        expect(within(history).getByText(/Approved by ana/)).toBeTruthy();
        await userEvent.click(within(history).getByRole('button', { name: 'Show steps' }));
        expect(within(history).getByText('No steps were reported.')).toBeTruthy();
    });

    it('hides Approve from the person who requested it', async () => {
        api.getRegionalOperations.mockResolvedValue([
            op({ id: 2, status: 'pending_approval', requested_by: 'ana', member_id: 1 }),
            op({ id: 1, status: 'pending_approval', requested_by: 'ben', member_id: 2 }),
        ]);
        render(<RegionalOperations />);
        await screen.findByText('Restart Alder');
        expect(screen.queryByRole('button', { name: 'Approve: Restart Alder' })).toBeNull();
        expect(screen.getByText('Needs a second admin')).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Approve: Restart Birch' })).toBeTruthy();
    });

    it('approves after confirming', async () => {
        api.getRegionalOperations.mockResolvedValue([op({ id: 7, status: 'pending_approval', member_id: 2 })]);
        api.approveRegionalOperation.mockResolvedValue(op({ id: 7, status: 'approved' }));
        render(<RegionalOperations />);
        const approve = await screen.findByRole('button', { name: 'Approve: Restart Birch' });

        dialog.confirm.mockResolvedValueOnce(false);
        await userEvent.click(approve);
        expect(api.approveRegionalOperation).not.toHaveBeenCalled();

        dialog.confirm.mockResolvedValueOnce(true);
        await userEvent.click(approve);
        expect(dialog.confirm.mock.calls[1][0].message).toContain('Restart Birch');
        await waitFor(() => expect(api.approveRegionalOperation).toHaveBeenCalledWith(7));
    });

    it('shows a same-person refusal from the server', async () => {
        api.getRegionalOperations.mockResolvedValue([op({ id: 7, status: 'pending_approval', member_id: 2 })]);
        api.approveRegionalOperation.mockRejectedValue(Object.assign(new Error('You asked for this.'), { status: 409, detail: { error: 'same_person', message: 'You asked for this.' } }));
        dialog.confirm.mockResolvedValue(true);
        render(<RegionalOperations />);
        await userEvent.click(await screen.findByRole('button', { name: 'Approve: Restart Birch' }));
        expect((await screen.findByRole('alert')).textContent).toContain('Needs a second admin');
    });

    it('files a new operation after a confirm that names it', async () => {
        api.createRegionalOperation.mockResolvedValue(op({ id: 9, status: 'pending_approval', kind: 'upgrade', tag: 'v1.9.1' }));
        dialog.confirm.mockResolvedValue(true);
        render(<RegionalOperations />);
        await screen.findByText('No operations yet.');
        await waitFor(() => expect(screen.getByRole('button', { name: 'New operation' }).hasAttribute('disabled')).toBe(false));
        await userEvent.click(screen.getByRole('button', { name: 'New operation' }));

        const dlg = await screen.findByRole('dialog');
        const memberSelect = within(dlg).getByLabelText(/Member/) as HTMLSelectElement;
        // Members of kind member only.
        expect(Array.from(memberSelect.options).map(o => o.text)).toEqual(['Choose…', 'Alder', 'Birch']);
        await userEvent.selectOptions(memberSelect, '1');
        const submit = within(dlg).getByRole('button', { name: 'Request' });
        expect(submit.hasAttribute('disabled')).toBe(true); // upgrade needs a tag
        await userEvent.type(within(dlg).getByLabelText(/Release tag/), 'v1.9.1');
        await userEvent.type(within(dlg).getByLabelText('Reason'), 'Security fix');
        await userEvent.click(submit);

        await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({
            member_id: 1, kind: 'upgrade', tag: 'v1.9.1', reason: 'Security fix',
        }));
        expect(dialog.confirm.mock.calls[0][0].message).toContain('Upgrade Alder to v1.9.1');
        await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    });

    it('sends no tag for a restart and nothing when the confirm is declined', async () => {
        render(<RegionalOperations />);
        await screen.findByText('No operations yet.');
        await waitFor(() => expect(screen.getByRole('button', { name: 'New operation' }).hasAttribute('disabled')).toBe(false));
        await userEvent.click(screen.getByRole('button', { name: 'New operation' }));
        const dlg = await screen.findByRole('dialog');
        await userEvent.selectOptions(within(dlg).getByLabelText(/Member/), '2');
        await userEvent.selectOptions(within(dlg).getByLabelText('Action'), 'restart');
        expect(within(dlg).queryByLabelText(/Release tag/)).toBeNull();

        dialog.confirm.mockResolvedValueOnce(false);
        await userEvent.click(within(dlg).getByRole('button', { name: 'Request' }));
        expect(api.createRegionalOperation).not.toHaveBeenCalled();

        dialog.confirm.mockResolvedValueOnce(true);
        api.createRegionalOperation.mockResolvedValue(op({}));
        await userEvent.click(within(dlg).getByRole('button', { name: 'Request' }));
        await waitFor(() => expect(api.createRegionalOperation).toHaveBeenCalledWith({
            member_id: 2, kind: 'restart', tag: null, reason: null,
        }));
    });

    it('shows one-open-per-member inline in the form', async () => {
        api.createRegionalOperation.mockRejectedValue(Object.assign(new Error('Open'), { status: 409, detail: { error: 'operation_open', message: 'Open' } }));
        dialog.confirm.mockResolvedValue(true);
        render(<RegionalOperations />);
        await screen.findByText('No operations yet.');
        await waitFor(() => expect(screen.getByRole('button', { name: 'New operation' }).hasAttribute('disabled')).toBe(false));
        await userEvent.click(screen.getByRole('button', { name: 'New operation' }));
        const dlg = await screen.findByRole('dialog');
        await userEvent.selectOptions(within(dlg).getByLabelText(/Member/), '2');
        await userEvent.selectOptions(within(dlg).getByLabelText('Action'), 'rollback');
        await userEvent.click(within(dlg).getByRole('button', { name: 'Request' }));
        expect((await within(dlg).findByRole('alert')).textContent).toContain('Birch already has an open operation.');
        expect(screen.getByRole('dialog')).toBeTruthy();
    });

    it('cancels a pending operation after confirming', async () => {
        api.getRegionalOperations.mockResolvedValue([op({ id: 3, status: 'pending_approval', requested_by: 'ana' })]);
        api.cancelRegionalOperation.mockResolvedValue(op({ id: 3, status: 'cancelled' }));
        dialog.confirm.mockResolvedValue(true);
        render(<RegionalOperations />);
        await userEvent.click(await screen.findByRole('button', { name: 'Cancel: Restart Alder' }));
        await waitFor(() => expect(api.cancelRegionalOperation).toHaveBeenCalledWith(3));
    });

    it('offers no Cancel once the operator has it', async () => {
        api.getRegionalOperations.mockResolvedValue([
            op({ id: 3, status: 'running', approved_by: 'ben', claimed_at: '2026-11-20T10:01:00Z' }),
            op({ id: 2, status: 'succeeded', member_id: 2 }),
        ]);
        render(<RegionalOperations />);
        await screen.findByText('Restart Alder');
        expect(screen.queryByRole('button', { name: /^Cancel:/ })).toBeNull();
    });

    it('polls every 5 s while something is running, and stops when it finishes', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        api.getRegionalOperations
            .mockResolvedValueOnce([op({ id: 4, status: 'running', approved_by: 'ben' })])
            .mockResolvedValueOnce([op({ id: 4, status: 'running', approved_by: 'ben',
                steps: [{ step: 'migrate', status: 'ok', detail: null, at: null }] })])
            .mockResolvedValue([op({ id: 4, status: 'succeeded', approved_by: 'ben', message: 'Done' })]);
        render(<RegionalOperations />);
        await screen.findByText('Waiting for the updater to report its first step…');
        expect(api.getRegionalOperations).toHaveBeenCalledTimes(1);

        await act(async () => { vi.advanceTimersByTime(POLL_MS); });
        await screen.findByText('Migrate');
        expect(api.getRegionalOperations).toHaveBeenCalledTimes(2);

        await act(async () => { vi.advanceTimersByTime(POLL_MS); });
        await screen.findByText('Done');
        expect(api.getRegionalOperations).toHaveBeenCalledTimes(3);

        await act(async () => { vi.advanceTimersByTime(POLL_MS * 3); });
        expect(api.getRegionalOperations).toHaveBeenCalledTimes(3);
    });

    it('does not poll when nothing is in progress', async () => {
        vi.useFakeTimers({ shouldAdvanceTime: true });
        api.getRegionalOperations.mockResolvedValue([op({ status: 'pending_approval' })]);
        render(<RegionalOperations />);
        await screen.findByText('Restart Alder');
        await act(async () => { vi.advanceTimersByTime(POLL_MS * 2); });
        expect(api.getRegionalOperations).toHaveBeenCalledTimes(1);
    });
});
