// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render as rtlRender, screen, cleanup, within, waitFor, fireEvent, configure } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

/**
 * Transfers between agencies on the staff request detail
 * (docs/design/regional-transfers.md): the send action only on a member
 * instance, and the transfer line wherever the detail carries one.
 */

const role = vi.hoisted(() => ({ config: {} as Record<string, unknown> }));

const { REQUESTS, DETAIL } = vi.hoisted(() => {
    const base = { service_code: 'pothole', service_name: 'Pothole', status: 'open', address: '1 Main', assigned_to: null, photos_pending_review: 0, manual_priority_score: null };
    const REQUESTS = [
        { ...base, id: 1, service_request_id: 'SR-001', description: 'Roads one', requested_datetime: '2026-06-03T10:00:00Z', assigned_department_id: 1, ai_analysis: { priority_score: 9 } },
        { ...base, id: 2, service_request_id: 'SR-002', service_name: 'Streetlight Out', service_code: 'streetlight', description: 'Parks two', requested_datetime: '2026-06-04T10:00:00Z', assigned_department_id: 2, ai_analysis: { priority_score: 2 } },
    ];
    const DETAIL = { ...REQUESTS[0], email: 'a@example.test', phone: null, first_name: 'A', last_name: 'B', lat: null, long: null, media_urls: [], ai_summary: null, custom_fields: null, external_links: [] };
    return { REQUESTS, DETAIL };
});

vi.mock('../services/api', () => {
    const api = {
        getRequests: vi.fn().mockResolvedValue(REQUESTS),
        getServices: vi.fn().mockResolvedValue([
            { id: 1, service_code: 'pothole', service_name: 'Pothole' },
            { id: 2, service_code: 'streetlight', service_name: 'Streetlight Out' },
        ]),
        getDepartments: vi.fn().mockResolvedValue([]),
        getStaffMembers: vi.fn().mockResolvedValue([]),
        getMapLayers: vi.fn().mockResolvedValue([]),
        getMapsConfig: vi.fn().mockResolvedValue({}),
        getRequestDetail: vi.fn().mockResolvedValue(DETAIL),
        getComments: vi.fn().mockResolvedValue([]),
        getAuditLog: vi.fn().mockResolvedValue([]),
        getRequestIntegrationLinks: vi.fn().mockResolvedValue([]),
        getAssetRelatedRequests: vi.fn().mockResolvedValue([]),
        updateRequest: vi.fn().mockResolvedValue(DETAIL),
        setPublicArchived: vi.fn().mockResolvedValue(DETAIL),
        acceptAiPriority: vi.fn().mockResolvedValue({}),
        deleteRequest: vi.fn().mockResolvedValue({}),
        createComment: vi.fn().mockResolvedValue({}),
        createManualIntake: vi.fn().mockResolvedValue({}),
        refreshRequestWorkOrder: vi.fn().mockResolvedValue({ ok: true, detail: 'Up to date.' }),
        exportRequests: vi.fn().mockResolvedValue({}),
        exportStatistics: vi.fn().mockResolvedValue({}),
        getStatistics: vi.fn().mockResolvedValue({}),
        getAdvancedStatistics: vi.fn().mockResolvedValue({}),
        getHeatmapData: vi.fn().mockResolvedValue(null),
        getSlaPerformance: vi.fn().mockResolvedValue(null),
        getRedirectedStatistics: vi.fn().mockResolvedValue(null),
        uploadImage: vi.fn().mockResolvedValue({ url: '' }),
        analyticsChat: vi.fn().mockResolvedValue({ response: '' }),
        getSystemConfig: vi.fn(async () => role.config),
        getTransferTargets: vi.fn().mockResolvedValue([{ id: 'beta', name: 'Beta Agency' }]),
        getTransferTargetServices: vi.fn().mockResolvedValue([{ service_code: 'road', service_name: 'Road damage' }]),
        sendTransfer: vi.fn(),
    };
    return { api, default: api };
});

// Map canvases, the print window and the side panels are each covered by their
// own suites; what is under test is the queue's own keyboard behaviour.
vi.mock('../components/StaffDashboardMap', () => ({ default: () => null }));
vi.mock('../components/DialogProvider', () => ({ useDialog: () => ({ confirm: async () => true, alert: async () => {} }) }));
vi.mock('../components/RequestDetailMap', () => ({ default: () => null }));
vi.mock('../components/SpatialBiasHeatmap', () => ({ default: () => null }));
vi.mock('../components/PrintWorkOrder', () => ({ default: () => null }));
vi.mock('../components/ActivityFeed', () => ({ default: () => null }));
vi.mock('../components/ManualIntake', () => ({ default: () => null }));
vi.mock('../components/NotificationSettings', () => ({ default: () => null }));
vi.mock('../context/SettingsContext', () => ({
    useSettings: () => ({ settings: { township_name: 'Testville', modules: {} }, isLoading: false }),
}));
vi.mock('../context/AuthContext', () => ({
    useAuth: () => ({
        user: { id: 1, username: 'clerk', full_name: 'Casey Clerk', role: 'staff', departments: [{ id: 1, name: 'Roads' }, { id: 2, name: 'Parks' }] },
        logout: vi.fn(),
    }),
}));

import { MemoryRouter } from 'react-router-dom';
import { AccessibilityProvider } from '../context/AccessibilityContext';
import StaffDashboard from './StaffDashboard';
import { resetRegionalRoleForTests } from '../hooks/useRegionalRole';

// The full dashboard mounts here; on a busy machine the default 1 s waits ran out.
configure({ asyncUtilTimeout: 5000 });
vi.setConfig({ testTimeout: 30000 });

const mount = () =>
    rtlRender(<StaffDashboard />, {
        wrapper: ({ children }) => (
            <MemoryRouter>
                <AccessibilityProvider>{children}</AccessibilityProvider>
            </MemoryRouter>
        ),
    });

// jsdom has no PointerEvent; framer-motion fires one when Enter lands on a
// whileTap element, which every request row is.
if (typeof window.PointerEvent === 'undefined') {
    (window as any).PointerEvent = class PointerEvent extends MouseEvent { };
}

beforeEach(() => {
    resetRegionalRoleForTests();
    localStorage.clear();
    window.history.replaceState(null, '', '/');
    window.scrollTo = vi.fn();
    Element.prototype.scrollTo = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    if (!window.matchMedia) {
        (window as any).matchMedia = () => ({
            matches: false,
            addEventListener: () => { },
            removeEventListener: () => { },
        });
    }
    // The focus moves are scheduled on rAF so they land after React commits.
    // Running it synchronously puts them inside act() where the test can see them.
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cb(0); return 0; });
    vi.stubGlobal('cancelAnimationFrame', () => { });
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
});

const gotoQueue = async (user: ReturnType<typeof userEvent.setup>) => {
    const nav = screen.getByRole('navigation', { name: 'Main' });
    await user.click(await within(nav).findByRole('button', { name: /^Open \d+ requests$/ }));
};

async function openPothole(user: ReturnType<typeof userEvent.setup>) {
    mount();
    await gotoQueue(user);
    const group = await screen.findByRole('group', { name: 'Filter by assignment' });
    await user.click(within(group).getByRole('button', { name: /My Departments/ }));
    await user.click(await screen.findByRole('button', { name: /Pothole/ }));
    await screen.findByRole('group', { name: 'Set request status' });
    // Let the role request settle.
    await new Promise(r => setTimeout(r, 0));
}

describe('staff dashboard: transfers between agencies', () => {
    it.each([
        ['absent', {}],
        ['standalone', { regional_role: 'standalone' }],
        ['host', { regional_role: 'host' }],
    ])('offers no send action when the role is %s', async (_name, config) => {
        role.config = config;
        const user = userEvent.setup();
        await openPothole(user);
        expect(screen.queryByRole('button', { name: 'Send to another agency' })).toBeNull();
        expect(screen.queryByRole('list', { name: 'Transfers' })).toBeNull();
    });

    it('shows the transfer line from the detail whatever the role', async () => {
        role.config = {};
        const { api } = await import('../services/api');
        (api.getRequestDetail as any).mockResolvedValue({
            ...DETAIL,
            transfers: [{ direction: 'in', other_agency: 'Alpha', other_request_id: 'A-9', other_tracking_url: 'https://a.example/t/A-9', note: null, created_at: null }],
        });
        const user = userEvent.setup();
        await openPothole(user);
        const list = await screen.findByRole('list', { name: 'Transfers' });
        expect(list.textContent).toContain('Transferred from Alpha');
        expect((within(list).getByRole('link', { name: /A-9/ }) as HTMLAnchorElement).target).toBe('_blank');
    });

    it('sends from a member, then refreshes the request and says where it went', async () => {
        role.config = { regional_role: 'member' };
        const { api } = await import('../services/api');
        (api.getRequestDetail as any).mockResolvedValue({ ...DETAIL });
        (api.sendTransfer as any).mockResolvedValue({ service_request_id: 'B-77', agency: 'Beta Agency', tracking_url: null });
        const user = userEvent.setup();
        await openPothole(user);
        await user.click(await screen.findByRole('button', { name: 'Send to another agency' }));
        const dialogEl = await screen.findByRole('dialog', { name: 'Send to another agency' });
        fireEvent.change(await within(dialogEl).findByLabelText(/^Agency/), { target: { value: 'beta' } });
        const category = within(dialogEl).getByLabelText(/^Category/) as HTMLSelectElement;
        await waitFor(() => expect(category.disabled).toBe(false));
        fireEvent.change(category, { target: { value: 'road' } });
        const calls = (api.getRequestDetail as any).mock.calls.length;
        (api.getRequestDetail as any).mockResolvedValue({
            ...DETAIL, status: 'closed',
            transfers: [{ direction: 'out', other_agency: 'Beta Agency', other_request_id: 'B-77', other_tracking_url: null, note: null, created_at: null }],
        });
        await user.click(within(dialogEl).getByRole('button', { name: 'Send' }));
        await waitFor(() => expect(api.sendTransfer).toHaveBeenCalledWith('SR-001', { target: 'beta', service_code: 'road', include_contact: true }));
        expect(await screen.findByText('Sent to Beta Agency as B-77')).toBeTruthy();
        await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Send to another agency' })).toBeNull());
        await waitFor(() => expect((api.getRequestDetail as any).mock.calls.length).toBeGreaterThan(calls));
        // Closed and transferred: the action is gone, the line is there.
        await waitFor(() => expect(screen.queryByRole('button', { name: 'Send to another agency' })).toBeNull());
        expect((await screen.findByRole('list', { name: 'Transfers' })).textContent).toContain('Transferred to Beta Agency');
    });

    it('hides the send action on a closed request', async () => {
        role.config = { regional_role: 'member' };
        const { api } = await import('../services/api');
        (api.getRequestDetail as any).mockResolvedValue({ ...DETAIL, status: 'closed' });
        const user = userEvent.setup();
        await openPothole(user);
        expect(screen.queryByRole('button', { name: 'Send to another agency' })).toBeNull();
    });
});
