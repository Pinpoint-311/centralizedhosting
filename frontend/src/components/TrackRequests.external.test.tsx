// @vitest-environment jsdom
import type React from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render as rtlRender, screen, cleanup, waitFor } from '@testing-library/react';

/**
 * A front door's tracker also lists requests kept on another system (a
 * SeeClickFix town). Those are commented on there: the detail shows a link to
 * the original instead of the comment box. Fictional data.
 */

const { REQUESTS, api } = vi.hoisted(() => {
    const REQUESTS = [
        {
            service_request_id: 'SCF-9000001', service_code: 'scf-7032', service_name: 'Pothole',
            status: 'in_progress', description: 'Pothole in the right lane.', address: '10 Elm Street',
            lat: null, long: null, requested_datetime: '2026-11-25T12:47:14+00:00', updated_datetime: null,
            closed_substatus: null, media_urls: [], photo_count: 0, completion_message: null,
            completion_photo_url: null, assigned_to: null, assigned_department_name: null,
            agency_name: 'Birchfield Borough', external_url: 'https://seeclickfix.com/issues/9000001',
        },
        {
            service_request_id: 'REQ-20261125-ALDE0001', service_code: 'POTHOLE', service_name: 'Pothole',
            status: 'open', description: 'Deep pothole near the curb.', address: '1 Main St',
            lat: null, long: null, requested_datetime: '2026-11-24T10:00:00+00:00', updated_datetime: null,
            closed_substatus: null, media_urls: [], photo_count: 0, completion_message: null,
            completion_photo_url: null, assigned_to: null, assigned_department_name: null,
            agency_name: 'Alder Township',
        },
    ];
    const api = {
        getPublicRequests: vi.fn().mockResolvedValue(REQUESTS),
        getPublicRequestDetail: vi.fn().mockImplementation(async (id: string) =>
            REQUESTS.find(r => r.service_request_id === id)),
        getPublicComments: vi.fn().mockResolvedValue([
            { id: 1, author_type: 'staff', username: 'Birchfield Borough', content: 'Crew scheduled.',
                visibility: 'external', created_at: '2026-11-25T13:00:00+00:00', updated_at: null },
        ]),
        getPublicAuditLog: vi.fn().mockResolvedValue([]),
        getMapsConfig: vi.fn().mockResolvedValue({}),
        addPublicComment: vi.fn(),
    };
    return { REQUESTS, api };
});

vi.mock('../services/api', () => ({ api, default: api }));
vi.mock('../hooks/useContentTranslation', () => ({
    useContentTranslation: (text: string) => ({ translatedText: text, isTranslating: false }),
}));
vi.mock('../context/TranslationContext', () => ({
    useTranslation: () => ({ language: 'en' }),
}));
vi.mock('./RequestDetailMap', () => ({ default: () => null }));

import { AccessibilityProvider } from '../context/AccessibilityContext';
import TrackRequests from './TrackRequests';

const render = (ui: React.ReactElement) => rtlRender(ui, { wrapper: AccessibilityProvider });

beforeEach(() => {
    localStorage.clear();
    window.scrollTo = vi.fn();
    if (!window.matchMedia) {
        (window as any).matchMedia = () => ({ matches: false, addEventListener: () => { }, removeEventListener: () => { } });
    }
});
afterEach(() => cleanup());

describe('a request kept on another system', () => {
    it('shows the town\'s comments and a link to the original, not the comment box', async () => {
        render(<TrackRequests initialRequestId={REQUESTS[0].service_request_id} selectedRequestId={REQUESTS[0].service_request_id} />);
        const link = await screen.findByRole('link', { name: /Comment on the original/ });
        expect(link.getAttribute('href')).toBe('https://seeclickfix.com/issues/9000001');
        expect(link.getAttribute('target')).toBe('_blank');
        expect(await screen.findByText('Crew scheduled.')).toBeTruthy();
        expect(screen.queryByLabelText('Add a comment to this request')).toBeNull();
        expect(screen.queryByRole('button', { name: /Post Comment/ })).toBeNull();
        expect(api.addPublicComment).not.toHaveBeenCalled();
    });

    it('a Pinpoint town\'s request keeps the comment box', async () => {
        render(<TrackRequests initialRequestId={REQUESTS[1].service_request_id} selectedRequestId={REQUESTS[1].service_request_id} />);
        expect(await screen.findByLabelText('Add a comment to this request')).toBeTruthy();
        await waitFor(() => expect(screen.queryByTestId('external-original-link')).toBeNull());
    });

    it('a link that is not https is not shown', async () => {
        const bad = { ...REQUESTS[0], service_request_id: 'SCF-9000002', external_url: 'javascript:alert(1)' };
        REQUESTS.push(bad);
        render(<TrackRequests initialRequestId={bad.service_request_id} selectedRequestId={bad.service_request_id} />);
        expect(await screen.findByLabelText('Add a comment to this request')).toBeTruthy();
        expect(screen.queryByTestId('external-original-link')).toBeNull();
        REQUESTS.pop();
    });
});
