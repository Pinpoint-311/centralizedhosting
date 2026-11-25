// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalMembers: vi.fn(),
    createRegionalMember: vi.fn(),
    updateRegionalMember: vi.fn(),
    deleteRegionalMember: vi.fn(),
    setRegionalMemberKey: vi.fn(),
    deleteRegionalMemberKey: vi.fn(),
    checkRegionalMember: vi.fn(),
    issueRegionalMemberLinkToken: vi.fn(),
    deleteRegionalMemberLinkToken: vi.fn(),
    uploadImage: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

import RegionalMembers from './RegionalMembers';

const base = {
    municipality: null, is_host_agency: false, base_url: null, public_url: null, color: '#6366f1',
    phone: null, email: null, website: null, note: null, aliases: [], road_categories: [], seal_url: null,
    has_api_key: false, sort_order: 0, created_at: null, updated_at: null,
};
const alpha = { ...base, id: 1, slug: 'alpha', kind: 'member' as const, display_name: 'Alpha', has_api_key: true, base_url: 'http://alpha.internal' };
const beta = { ...base, id: 2, slug: 'beta', kind: 'non_member' as const, display_name: 'Beta' };
const gamma = { ...base, id: 3, slug: 'gamma', kind: 'agency' as const, display_name: 'Gamma' };

beforeEach(() => {
    api.getRegionalMembers.mockResolvedValue([alpha, beta, gamma]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('RegionalMembers', () => {
    it('groups members by kind and shows whether a key is stored', async () => {
        render(<RegionalMembers />);
        const members = await screen.findByRole('region', { name: 'Members' });
        expect(within(members).getByText('Alpha')).toBeTruthy();
        expect(within(members).getByText('Key stored')).toBeTruthy();
        expect(within(screen.getByRole('region', { name: 'Non-participating' })).getByText('Beta')).toBeTruthy();
        expect(within(screen.getByRole('region', { name: 'Other agencies' })).getByText('Gamma')).toBeTruthy();
        // Check is offered only where there is an instance to probe.
        expect(screen.getAllByRole('button', { name: /^Check / })).toHaveLength(1);
    });

    it('checks a member and shows the result as badges', async () => {
        api.checkRegionalMember.mockResolvedValue({ reachable: true, version: '1.2.3', key: 'invalid', sharing: false, checked_at: null });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Check Alpha' }));
        expect(api.checkRegionalMember).toHaveBeenCalledWith(1);
        const result = await screen.findByRole('status', { name: 'Check result' });
        expect(result.textContent).toContain('Reachable');
        expect(result.textContent).toContain('1.2.3');
        expect(result.textContent).toContain('Key invalid');
        expect(result.textContent).toContain('Sharing off');
    });

    it('sets the key through a password field and never shows a stored key', async () => {
        api.setRegionalMemberKey.mockResolvedValue({ ...alpha, has_api_key: true });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Edit Alpha' }));
        const field = await screen.findByLabelText('Front door key') as HTMLInputElement;
        expect(field.type).toBe('password');
        expect(field.value).toBe('');
        await userEvent.type(field, 'secret-key');
        await userEvent.click(screen.getByRole('button', { name: 'Save key' }));
        await waitFor(() => expect(api.setRegionalMemberKey).toHaveBeenCalledWith(1, 'secret-key'));
        expect(field.value).toBe('');
        expect(screen.getByRole('button', { name: 'Remove key' })).toBeTruthy();
    });

    it('shows only the fields for the kind', async () => {
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
        const dialogEl = await screen.findByRole('dialog');
        expect(within(dialogEl).getByLabelText('Internal address')).toBeTruthy();
        expect(within(dialogEl).queryByLabelText('Reporting tool')).toBeNull();
        fireEvent.change(within(dialogEl).getByLabelText('Kind'), { target: { value: 'non_member' } });
        expect(within(dialogEl).queryByLabelText('Internal address')).toBeNull();
        expect(within(dialogEl).queryByLabelText('Front door key')).toBeNull();
        expect(within(dialogEl).getByLabelText('Reporting tool')).toBeTruthy();
        expect(within(dialogEl).getByLabelText('Reporting tool link')).toBeTruthy();
    });

    it('creates a member with the fields for its kind', async () => {
        api.createRegionalMember.mockResolvedValue({ ...gamma, id: 9, slug: 'delta', display_name: 'Delta' });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
        const dialogEl = await screen.findByRole('dialog');
        fireEvent.change(within(dialogEl).getByLabelText('Kind'), { target: { value: 'agency' } });
        await userEvent.type(within(dialogEl).getByLabelText(/^Name/), 'Delta');
        await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'delta');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Add member' }));
        await waitFor(() => expect(api.createRegionalMember).toHaveBeenCalled());
        const body = api.createRegionalMember.mock.calls[0][0];
        expect(body).toMatchObject({ kind: 'agency', slug: 'delta', display_name: 'Delta' });
        expect(body).not.toHaveProperty('base_url');
        expect(body).not.toHaveProperty('municipality');
    });

    it('asks before deleting', async () => {
        dialog.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
        api.deleteRegionalMember.mockResolvedValue(undefined);
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Delete Beta' }));
        expect(dialog.confirm).toHaveBeenCalledTimes(1);
        expect(api.deleteRegionalMember).not.toHaveBeenCalled();
        await userEvent.click(screen.getByRole('button', { name: 'Delete Beta' }));
        await waitFor(() => expect(api.deleteRegionalMember).toHaveBeenCalledWith(2));
        await waitFor(() => expect(screen.queryByText('Beta')).toBeNull());
    });

    it('shows a Link token badge and offers the action on members only', async () => {
        api.getRegionalMembers.mockResolvedValue([{ ...alpha, has_link_token: true }, beta, gamma]);
        render(<RegionalMembers />);
        const members = await screen.findByRole('region', { name: 'Members' });
        expect(within(members).getByText('Link token', { selector: 'span *, span' })).toBeTruthy();
        expect(screen.getAllByRole('button', { name: /^Link token for / })).toHaveLength(1);
    });

    it('issues a link token and shows it once with a copy button', async () => {
        api.issueRegionalMemberLinkToken.mockResolvedValue({ token: 'lt_secret' });
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Link token for Alpha' }));
        const dialogEl = await screen.findByRole('dialog');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Issue' }));
        await waitFor(() => expect(api.issueRegionalMemberLinkToken).toHaveBeenCalledWith(1));
        // No existing token: nothing to confirm.
        expect(dialog.confirm).not.toHaveBeenCalled();
        expect((await within(dialogEl).findByTestId('link-new-token')).textContent).toContain('lt_secret');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Copy token' }));
        expect(writeText).toHaveBeenCalledWith('lt_secret');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Done' }));
        // Closed: the token is gone, the badge stays.
        await waitFor(() => expect(screen.queryByText('lt_secret')).toBeNull());
        const members = screen.getByRole('region', { name: 'Members' });
        expect(within(members).getByText('Link token', { selector: 'span *, span' })).toBeTruthy();
    });

    it('confirms before replacing a token, and revokes', async () => {
        api.getRegionalMembers.mockResolvedValue([{ ...alpha, has_link_token: true }, beta, gamma]);
        api.issueRegionalMemberLinkToken.mockResolvedValue({ token: 'lt_new' });
        api.deleteRegionalMemberLinkToken.mockResolvedValue(undefined);
        dialog.confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
        render(<RegionalMembers />);
        await userEvent.click(await screen.findByRole('button', { name: 'Link token for Alpha' }));
        const dialogEl = await screen.findByRole('dialog');
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Replace' }));
        expect(dialog.confirm).toHaveBeenCalledTimes(1);
        expect(api.issueRegionalMemberLinkToken).not.toHaveBeenCalled();
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Revoke' }));
        await waitFor(() => expect(api.deleteRegionalMemberLinkToken).toHaveBeenCalledWith(1));
        expect(await within(dialogEl).findByText('No token')).toBeTruthy();
        expect(within(dialogEl).getByRole('button', { name: 'Issue' })).toBeTruthy();
    });

    describe('members on another system', () => {
        const portal = 'https://seeclickfix.com/web_portal/AbC123xyz';
        const lakemoor = {
            ...base, id: 4, slug: 'lakemoor', kind: 'member' as const, display_name: 'Lakemoor',
            public_url: `${portal}/issues/map`,
            system: { provider: 'seeclickfix' as const, portal_url: portal, organizations: ['Lakemoor Township'] },
        };

        it('shows the system on each member and no Pinpoint actions for another system', async () => {
            api.getRegionalMembers.mockResolvedValue([alpha, lakemoor, beta, gamma]);
            render(<RegionalMembers />);
            const members = await screen.findByRole('region', { name: 'Members' });
            expect(within(members).getByText('SeeClickFix')).toBeTruthy();
            expect(within(members).getByText('Pinpoint')).toBeTruthy();
            expect(within(members).getAllByText(/Key stored|No key/)).toHaveLength(1);
            expect(screen.queryByRole('button', { name: 'Check Lakemoor' })).toBeNull();
            expect(screen.queryByRole('button', { name: 'Link token for Lakemoor' })).toBeNull();
            expect(screen.getByRole('button', { name: 'Check Alpha' })).toBeTruthy();
        });

        it('swaps the address and key fields for the portal link and organizations', async () => {
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
            const dialogEl = await screen.findByRole('dialog');
            expect(within(dialogEl).queryByLabelText(/^Portal link/)).toBeNull();
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: 'seeclickfix' } });
            expect(within(dialogEl).getByLabelText(/^Portal link/)).toBeTruthy();
            expect(within(dialogEl).getByLabelText(/^Organizations/)).toBeTruthy();
            expect(within(dialogEl).queryByLabelText('Internal address')).toBeNull();
            expect(within(dialogEl).queryByLabelText('Front door key')).toBeNull();
            expect(within(dialogEl).queryByText('Host agency')).toBeNull();
        });

        it('creates a SeeClickFix member with its portal and organizations, and no address or key', async () => {
            api.createRegionalMember.mockResolvedValue({ ...lakemoor, id: 9 });
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Add member' }));
            const dialogEl = await screen.findByRole('dialog');
            await userEvent.type(within(dialogEl).getByLabelText(/^Name(?! in)/), 'Lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText(/^ID/), 'lakemoor');
            await userEvent.type(within(dialogEl).getByLabelText('Internal address'), 'http://lakemoor-api:8000');
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: 'seeclickfix' } });
            const submit = within(dialogEl).getByRole('button', { name: 'Add member' }) as HTMLButtonElement;
            expect(submit.disabled).toBe(true);
            await userEvent.type(within(dialogEl).getByLabelText(/^Portal link/), 'https://example.com/x');
            expect(await within(dialogEl).findByText(/Use https:\/\/seeclickfix\.com/)).toBeTruthy();
            await userEvent.clear(within(dialogEl).getByLabelText(/^Portal link/));
            await userEvent.type(within(dialogEl).getByLabelText(/^Portal link/), portal);
            await userEvent.type(within(dialogEl).getByLabelText(/^Organizations/), 'Lakemoor Township{enter}{enter}Lakemoor Water ');
            expect(submit.disabled).toBe(false);
            await userEvent.click(submit);
            await waitFor(() => expect(api.createRegionalMember).toHaveBeenCalled());
            const body = api.createRegionalMember.mock.calls[0][0];
            expect(body).toMatchObject({
                kind: 'member', slug: 'lakemoor',
                system: { provider: 'seeclickfix', portal_url: portal, organizations: ['Lakemoor Township', 'Lakemoor Water'] },
            });
            expect(body).not.toHaveProperty('base_url');
            expect(body).not.toHaveProperty('is_host_agency');
            expect(api.setRegionalMemberKey).not.toHaveBeenCalled();
        });

        it('edits an existing one and can switch it back to Pinpoint', async () => {
            api.getRegionalMembers.mockResolvedValue([lakemoor]);
            api.updateRegionalMember.mockResolvedValue({ ...lakemoor, system: null });
            render(<RegionalMembers />);
            await userEvent.click(await screen.findByRole('button', { name: 'Edit Lakemoor' }));
            const dialogEl = await screen.findByRole('dialog');
            expect((within(dialogEl).getByLabelText(/^Portal link/) as HTMLInputElement).value).toBe(portal);
            expect((within(dialogEl).getByLabelText(/^Organizations/) as HTMLTextAreaElement).value).toBe('Lakemoor Township');
            fireEvent.change(within(dialogEl).getByLabelText('System'), { target: { value: '' } });
            expect(within(dialogEl).getByLabelText('Internal address')).toBeTruthy();
            await userEvent.click(within(dialogEl).getByRole('button', { name: 'Save' }));
            await waitFor(() => expect(api.updateRegionalMember).toHaveBeenCalled());
            expect(api.updateRegionalMember.mock.calls[0][1]).toMatchObject({ system: null });
        });
    });
});
