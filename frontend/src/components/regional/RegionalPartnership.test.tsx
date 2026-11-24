// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalPartnership: vi.fn(),
    updateRegionalPartnership: vi.fn(),
    setRegionalLinkToken: vi.fn(),
    deleteRegionalLinkToken: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

import RegionalPartnership from './RegionalPartnership';

const base = { frontdoor_url: null, has_link_token: false, sends_transfers: false, accepts_transfers: false, host_operations: false, recovery_email: null };

async function open() {
    render(<RegionalPartnership />);
    await userEvent.click(screen.getByRole('button', { name: /Regional partnership/ }));
    await screen.findByLabelText('Front door address');
}

beforeEach(() => {
    api.getRegionalPartnership.mockResolvedValue({ ...base });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('RegionalPartnership', () => {
    it('saves the front door address when the field is left', async () => {
        api.updateRegionalPartnership.mockResolvedValue({ ...base, frontdoor_url: 'https://region.example' });
        await open();
        const field = screen.getByLabelText('Front door address') as HTMLInputElement;
        await userEvent.type(field, 'https://region.example');
        fireEvent.blur(field);
        await waitFor(() => expect(api.updateRegionalPartnership).toHaveBeenCalledWith({ frontdoor_url: 'https://region.example' }));
        // Unchanged: nothing sent again.
        fireEvent.blur(field);
        expect(api.updateRegionalPartnership).toHaveBeenCalledTimes(1);
    });

    it('stores the link token write-only and offers Remove once set', async () => {
        api.setRegionalLinkToken.mockResolvedValue(undefined);
        await open();
        const field = screen.getByLabelText('Link token') as HTMLInputElement;
        expect(field.type).toBe('password');
        await userEvent.type(field, 'tok-123');
        await userEvent.click(screen.getByRole('button', { name: 'Save token' }));
        await waitFor(() => expect(api.setRegionalLinkToken).toHaveBeenCalledWith('tok-123'));
        expect(await screen.findByText('Token stored')).toBeTruthy();
        expect(screen.queryByLabelText('Link token')).toBeNull();

        dialog.confirm.mockResolvedValueOnce(true);
        api.deleteRegionalLinkToken.mockResolvedValue({ ...base });
        await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
        await waitFor(() => expect(api.deleteRegionalLinkToken).toHaveBeenCalled());
        expect(await screen.findByLabelText('Link token')).toBeTruthy();
    });

    it('puts each switch on its own', async () => {
        api.getRegionalPartnership.mockResolvedValue({ ...base, frontdoor_url: 'https://region.example', has_link_token: true });
        api.updateRegionalPartnership.mockResolvedValue({ ...base, frontdoor_url: 'https://region.example', has_link_token: true, sends_transfers: true });
        await open();
        expect(screen.getByText('Linked')).toBeTruthy();
        const sends = screen.getByRole('switch', { name: 'Send transfers' });
        const accepts = screen.getByRole('switch', { name: 'Accept transfers' });
        expect(sends.getAttribute('aria-checked')).toBe('false');
        await userEvent.click(sends);
        await waitFor(() => expect(api.updateRegionalPartnership).toHaveBeenCalledWith({ sends_transfers: true }));
        await waitFor(() => expect(sends.getAttribute('aria-checked')).toBe('true'));
        expect(accepts.getAttribute('aria-checked')).toBe('false');
    });

    it('shows a failed save inline', async () => {
        api.updateRegionalPartnership.mockRejectedValue(new Error('Not allowed'));
        await open();
        await userEvent.click(screen.getByRole('switch', { name: 'Accept transfers' }));
        expect((await screen.findByRole('alert')).textContent).toContain('Not allowed');
    });

    it('turns "Host may operate" on with its own switch', async () => {
        api.updateRegionalPartnership.mockResolvedValue({ ...base, host_operations: true });
        await open();
        const sw = screen.getByRole('switch', { name: 'Host may operate' });
        expect(sw.getAttribute('aria-checked')).toBe('false');
        expect(document.getElementById(sw.getAttribute('aria-describedby') || '')?.textContent).toBe('Upgrade, roll back, restart');
        await userEvent.click(sw);
        await waitFor(() => expect(api.updateRegionalPartnership).toHaveBeenCalledWith({ host_operations: true }));
        await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'));
    });

    it('saves the recovery contact on leaving the field, and clears it', async () => {
        api.updateRegionalPartnership.mockResolvedValue({ ...base, recovery_email: 'it@member.example' });
        await open();
        const field = screen.getByLabelText('Recovery contact') as HTMLInputElement;
        expect(field.type).toBe('email');
        await userEvent.type(field, 'it@member.example');
        fireEvent.blur(field);
        await waitFor(() => expect(api.updateRegionalPartnership).toHaveBeenCalledWith({ recovery_email: 'it@member.example' }));

        api.updateRegionalPartnership.mockResolvedValue({ ...base });
        await userEvent.clear(field);
        fireEvent.blur(field);
        await waitFor(() => expect(api.updateRegionalPartnership).toHaveBeenLastCalledWith({ recovery_email: null }));
    });

    it('does not send a recovery contact that is not an email address', async () => {
        await open();
        const field = screen.getByLabelText('Recovery contact');
        await userEvent.type(field, 'not an address');
        fireEvent.blur(field);
        expect((await screen.findByRole('alert')).textContent).toContain('Enter an email address');
        expect(api.updateRegionalPartnership).not.toHaveBeenCalled();
    });
});
