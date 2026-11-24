// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

window.scrollTo = (() => {}) as typeof window.scrollTo;

const api = vi.hoisted(() => ({
    getRegionalAgreements: vi.fn(),
    getRegionalMembers: vi.fn(),
    createRegionalAgreement: vi.fn(),
    updateRegionalAgreement: vi.fn(),
    deleteRegionalAgreement: vi.fn(),
    uploadRegionalAgreementDocument: vi.fn(),
    getRegionalAgreementDocument: vi.fn(),
    deleteRegionalAgreementDocument: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api, default: api }));

const dialog = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }));
vi.mock('../DialogProvider', () => ({ useDialog: () => dialog }));

import RegionalAgreements, { renewalDue } from './RegionalAgreements';

const iso = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);

const member = { id: 1, slug: 'alpha', kind: 'member', display_name: 'Alpha' };
const soon = {
    id: 10, member_id: 1, title: 'Data sharing', status: 'active', signed_on: '2026-01-15', renews_on: iso(30),
    notes: null, has_document: true, document_name: 'signed.pdf', updated_by: null, updated_at: null,
};
const later = { ...soon, id: 11, title: 'Hosting', status: 'draft', renews_on: iso(200), has_document: false, document_name: null };

beforeEach(() => {
    api.getRegionalAgreements.mockResolvedValue([soon, later]);
    api.getRegionalMembers.mockResolvedValue([member]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('renewalDue', () => {
    it('flags renewals within 60 days on live agreements', () => {
        expect(renewalDue({ renews_on: iso(30), status: 'active' })).toBe(true);
        expect(renewalDue({ renews_on: iso(90), status: 'active' })).toBe(false);
        expect(renewalDue({ renews_on: iso(30), status: 'ended' })).toBe(false);
        expect(renewalDue({ renews_on: null, status: 'active' })).toBe(false);
    });
});

describe('RegionalAgreements', () => {
    it('lists agreements with member, status and renewal highlight', async () => {
        render(<RegionalAgreements />);
        expect(await screen.findByText('Data sharing')).toBeTruthy();
        expect(screen.getAllByText('Alpha')).toHaveLength(2);
        expect(screen.getByText('Active')).toBeTruthy();
        expect(screen.getByText('Draft')).toBeTruthy();
        expect(screen.getAllByText('(renewal due)')).toHaveLength(1);
        expect(screen.getByRole('button', { name: 'View PDF for Data sharing' })).toBeTruthy();
        expect(screen.getByRole('button', { name: 'Upload PDF for Hosting' })).toBeTruthy();
    });

    it('uploads a signed PDF', async () => {
        api.uploadRegionalAgreementDocument.mockResolvedValue({ ...later, has_document: true, document_name: 'x.pdf' });
        render(<RegionalAgreements />);
        await screen.findByText('Hosting');
        const input = screen.getByTestId('agreement-file-input') as HTMLInputElement;
        const click = vi.spyOn(input, 'click').mockImplementation(() => {});
        await userEvent.click(screen.getByRole('button', { name: 'Upload PDF for Hosting' }));
        expect(click).toHaveBeenCalled();
        const file = new File(['%PDF-1.4'], 'x.pdf', { type: 'application/pdf' });
        fireEvent.change(input, { target: { files: [file] } });
        await waitFor(() => expect(api.uploadRegionalAgreementDocument).toHaveBeenCalledWith(11, file));
        expect(await screen.findByRole('button', { name: 'View PDF for Hosting' })).toBeTruthy();
    });

    it('refuses a file that is not a PDF', async () => {
        render(<RegionalAgreements />);
        await screen.findByText('Hosting');
        const input = screen.getByTestId('agreement-file-input') as HTMLInputElement;
        vi.spyOn(input, 'click').mockImplementation(() => {});
        await userEvent.click(screen.getByRole('button', { name: 'Upload PDF for Hosting' }));
        fireEvent.change(input, { target: { files: [new File(['x'], 'x.png', { type: 'image/png' })] } });
        expect((await screen.findByRole('alert')).textContent).toContain('PDF only');
        expect(api.uploadRegionalAgreementDocument).not.toHaveBeenCalled();
    });

    it('opens the document as a blob fetched with the session', async () => {
        api.getRegionalAgreementDocument.mockResolvedValue(new Blob(['%PDF'], { type: 'application/pdf' }));
        const win = { location: { href: '' }, close: vi.fn() };
        const open = vi.spyOn(window, 'open').mockReturnValue(win as unknown as Window);
        const createObjectURL = vi.fn(() => 'blob:doc');
        Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
        render(<RegionalAgreements />);
        await userEvent.click(await screen.findByRole('button', { name: 'View PDF for Data sharing' }));
        await waitFor(() => expect(api.getRegionalAgreementDocument).toHaveBeenCalledWith(10));
        await waitFor(() => expect(win.location.href).toBe('blob:doc'));
        open.mockRestore();
    });

    it('removes a document after confirming', async () => {
        dialog.confirm.mockResolvedValue(true);
        api.deleteRegionalAgreementDocument.mockResolvedValue({ ...soon, has_document: false, document_name: null });
        render(<RegionalAgreements />);
        await userEvent.click(await screen.findByRole('button', { name: 'Remove PDF from Data sharing' }));
        await waitFor(() => expect(api.deleteRegionalAgreementDocument).toHaveBeenCalledWith(10));
        expect(await screen.findByRole('button', { name: 'Upload PDF for Data sharing' })).toBeTruthy();
    });

    it('adds an agreement', async () => {
        api.createRegionalAgreement.mockResolvedValue({ ...later, id: 12, title: 'New one' });
        render(<RegionalAgreements />);
        await screen.findByText('Hosting');
        await userEvent.click(screen.getByRole('button', { name: 'Add agreement' }));
        const dlg = await screen.findByRole('dialog');
        await userEvent.type(screen.getByLabelText(/^Title/), 'New one');
        fireEvent.change(screen.getByLabelText('Renews'), { target: { value: '2027-03-01' } });
        await userEvent.click(dlg.querySelector('button[type="submit"]') as HTMLButtonElement);
        await waitFor(() => expect(api.createRegionalAgreement).toHaveBeenCalledWith({
            member_id: 1, title: 'New one', status: 'draft', signed_on: null, renews_on: '2027-03-01', notes: null,
        }));
    });
});
