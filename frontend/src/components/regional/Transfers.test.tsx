// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getTransferTargets: vi.fn(),
    getTransferTargetServices: vi.fn(),
    sendTransfer: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

import { SendToAgencyModal, TransferLines } from './Transfers';

function refusal(detail: unknown, status = 409) {
    return Object.assign(new Error(typeof detail === 'string' ? detail : 'Refused'), { detail, status });
}

beforeEach(() => {
    api.getTransferTargets.mockResolvedValue([{ id: 'beta', name: 'Beta Agency' }, { id: 'gamma', name: 'Gamma Agency' }]);
    api.getTransferTargetServices.mockResolvedValue([
        { service_code: 'road', service_name: 'Road damage' },
        { service_code: 'light', service_name: 'Streetlight' },
    ]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

async function choose(dialogEl: HTMLElement) {
    const agency = await within(dialogEl).findByLabelText(/^Agency/);
    fireEvent.change(agency, { target: { value: 'beta' } });
    await waitFor(() => expect(api.getTransferTargetServices).toHaveBeenCalledWith('beta'));
    const category = within(dialogEl).getByLabelText(/^Category/) as HTMLSelectElement;
    await waitFor(() => expect(category.disabled).toBe(false));
    fireEvent.change(category, { target: { value: 'road' } });
}

describe('SendToAgencyModal', () => {
    it('lists the agencies that accept, then their categories', async () => {
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={() => {}} />);
        const dialogEl = await screen.findByRole('dialog', { name: 'Send to another agency' });
        const agency = await within(dialogEl).findByLabelText(/^Agency/);
        expect(within(agency).getByRole('option', { name: 'Beta Agency' })).toBeTruthy();
        expect(within(agency).getByRole('option', { name: 'Gamma Agency' })).toBeTruthy();
        expect((within(dialogEl).getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(true);
        await choose(dialogEl);
        const category = within(dialogEl).getByLabelText(/^Category/);
        expect(within(category).getByRole('option', { name: 'Road damage' })).toBeTruthy();
        expect((within(dialogEl).getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(false);
        // Contact goes along unless unticked.
        expect((within(dialogEl).getByLabelText('Include resident contact') as HTMLInputElement).checked).toBe(true);
    });

    it('says so when no agency accepts transfers', async () => {
        api.getTransferTargets.mockResolvedValue([]);
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={() => {}} />);
        expect(await screen.findByText('No agencies accept transfers')).toBeTruthy();
        expect(screen.queryByRole('button', { name: 'Send' })).toBeNull();
    });

    it('sends the choice, note and contact flag, and reports the new request', async () => {
        const onSent = vi.fn();
        api.sendTransfer.mockResolvedValue({ service_request_id: 'B-77', agency: 'Beta Agency', tracking_url: 'https://b.example/t/B-77' });
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={onSent} />);
        const dialogEl = await screen.findByRole('dialog');
        await choose(dialogEl);
        const note = within(dialogEl).getByLabelText('Note for the resident') as HTMLTextAreaElement;
        expect(note.maxLength).toBe(500);
        await userEvent.type(note, '  County road  ');
        await userEvent.click(within(dialogEl).getByLabelText('Include resident contact'));
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Send' }));
        await waitFor(() => expect(onSent).toHaveBeenCalledWith({ service_request_id: 'B-77', agency: 'Beta Agency', tracking_url: 'https://b.example/t/B-77' }));
        expect(api.sendTransfer).toHaveBeenCalledWith('SR-1', {
            target: 'beta', service_code: 'road', note: 'County road', include_contact: false,
        });
    });

    it('leaves the note out when it is empty', async () => {
        api.sendTransfer.mockResolvedValue({ service_request_id: 'B-1', agency: 'Beta Agency', tracking_url: null });
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={() => {}} />);
        const dialogEl = await screen.findByRole('dialog');
        await choose(dialogEl);
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Send' }));
        await waitFor(() => expect(api.sendTransfer).toHaveBeenCalled());
        expect(api.sendTransfer.mock.calls[0][1]).toEqual({ target: 'beta', service_code: 'road', include_contact: true });
    });

    it.each([
        ['a bare code', 'transfers_off'],
        ['an {error} body', { error: 'transfers_off' }],
    ])('shows a short message when transfers are off (%s)', async (_name, detail) => {
        const onSent = vi.fn();
        api.sendTransfer.mockRejectedValue(refusal(detail));
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={onSent} />);
        const dialogEl = await screen.findByRole('dialog');
        await choose(dialogEl);
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Send' }));
        const alert = await within(dialogEl).findByRole('alert');
        expect(alert.textContent).toBe('Transfers are off.');
        expect(onSent).not.toHaveBeenCalled();
    });

    it('shows the front door error inline', async () => {
        api.sendTransfer.mockRejectedValue(refusal('Front door unreachable', 502));
        render(<SendToAgencyModal isOpen onClose={() => {}} requestId="SR-1" onSent={() => {}} />);
        const dialogEl = await screen.findByRole('dialog');
        await choose(dialogEl);
        await userEvent.click(within(dialogEl).getByRole('button', { name: 'Send' }));
        expect((await within(dialogEl).findByRole('alert')).textContent).toBe('Front door unreachable');
    });
});

describe('TransferLines', () => {
    it('renders nothing without transfers', () => {
        const { container } = render(<TransferLines transfers={undefined} />);
        expect(container.innerHTML).toBe('');
    });

    it('links the other request in a new tab', () => {
        render(<TransferLines transfers={[
            { direction: 'in', other_agency: 'Alpha', other_request_id: 'A-1', other_tracking_url: 'https://a.example/t/A-1', note: null, created_at: null },
            { direction: 'out', other_agency: 'Beta', other_request_id: 'B-2', other_tracking_url: null, note: 'x', created_at: null },
        ]} />);
        const list = screen.getByRole('list', { name: 'Transfers' });
        const items = within(list).getAllByRole('listitem');
        expect(items[0].textContent).toContain('Transferred from Alpha');
        const link = within(items[0]).getByRole('link', { name: /A-1/ }) as HTMLAnchorElement;
        expect(link.href).toBe('https://a.example/t/A-1');
        expect(link.target).toBe('_blank');
        expect(link.rel).toContain('noopener');
        expect(items[1].textContent).toContain('Transferred to Beta');
        expect(items[1].textContent).toContain('B-2');
        expect(within(items[1]).queryByRole('link')).toBeNull();
    });
});
