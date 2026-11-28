// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, waitFor } from '@testing-library/react';

/**
 * The report form's map shows a resident the parcels or zones that matter to
 * the category they are reporting in: the polygon layers an admin put on the
 * portal for that category (or for every category), from the public
 * geometry-only route. Nothing for a layer scoped to other categories, and
 * nothing at all until a category is given.
 */

const fake = vi.hoisted(() => {
    // Any method the picker calls on the map answers with a harmless stub; the
    // few the outline hook reads answer with a viewport at parcel zoom.
    const stub: any = new Proxy(function () { /* noop */ }, {
        get: (_t, key) => (key === 'then' ? undefined : stub),
        apply: () => stub,
    });
    const map = new Proxy({
        getBounds: () => ({ north: 40.01, south: 40.0, east: -74.0, west: -74.01 }),
        getZoom: () => 17,
        on: () => () => { /* off */ },
        addGeoJsonLayer: vi.fn(() => ({ remove: () => { /* gone */ } })),
        createMarkerLayer: vi.fn(() => ({ setMarkers: vi.fn(() => []), remove: vi.fn(), clear: vi.fn(),
            addMarker: vi.fn(), setVisible: vi.fn() })),
        destroy: () => { /* gone */ },
    } as Record<string, unknown>, {
        get: (t, key) => (key in t ? t[key as string] : key === 'then' ? undefined : stub),
    });
    return { map };
});

vi.mock('../maps', async () => {
    const actual = await vi.importActual<any>('../maps');
    return {
        ...actual,
        hasMapCredential: () => true,
        createMap: vi.fn(async () => fake.map),
        createGeocoder: vi.fn(async () => null),
    };
});

const api = vi.hoisted(() => ({
    getMapLayers: vi.fn(),
    getPublicLayerOutlines: vi.fn(),
    geocodeAddress: vi.fn(async () => null),
    reverseGeocode: vi.fn(async () => null),
}));
vi.mock('../services/api', () => ({ api, default: api }));

import LocationPicker from './LocationPicker';

const polygon = (id: number, resident_service_codes: string[] | null) => ({
    id, name: `Springfield layer ${id}`, fill_color: '#fff', stroke_color: '#000', fill_opacity: 0.1,
    stroke_width: 1, geojson: { type: 'FeatureCollection', features: [] }, is_active: true,
    show_on_resident_portal: true, visible_on_map: true, feature_storage: 'table', resident_service_codes,
});

beforeEach(() => {
    api.getMapLayers.mockResolvedValue([
        polygon(1, []), polygon(2, ['potholes']), polygon(3, ['streetlights']),
        // A point layer from the same list is never an outline.
        { ...polygon(4, []), feature_storage: 'inline', layer_type: 'point' },
    ]);
    api.getPublicLayerOutlines.mockResolvedValue({ type: 'FeatureCollection', features: [], zoom_in: false, limit: 1 });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const requested = () => [...new Set(api.getPublicLayerOutlines.mock.calls.map(c => c[0]))].sort();

describe('report form outlines', () => {
    it('requests outlines only for the layers that apply to the chosen category', async () => {
        render(<LocationPicker config={{ provider: 'google', apiKey: 'k' } as any} onChange={() => {}} outlineCategory="potholes" />);
        await waitFor(() => expect(requested()).toEqual([1, 2]));
    });

    it('draws no outlines without a category', async () => {
        render(<LocationPicker config={{ provider: 'google', apiKey: 'k' } as any} onChange={() => {}} />);
        await new Promise(r => setTimeout(r, 400));
        expect(api.getMapLayers).not.toHaveBeenCalled();
        expect(api.getPublicLayerOutlines).not.toHaveBeenCalled();
    });
});

const pointLayer = (id: number) => ({
    ...polygon(id, []), feature_storage: 'inline', layer_type: 'point',
    geojson: { type: 'FeatureCollection', features: [
        { type: 'Feature', geometry: { type: 'Point', coordinates: [-74.005, 40.005] }, properties: { asset_id: `A${id}` } }] },
});
const markerLayers = () => (fake.map.createMarkerLayer as any).mock.results.map((r: any) => r.value);

describe('a location-first form (outlineLayers given)', () => {
    it('draws outlines from the given list, without fetching one', async () => {
        render(<LocationPicker config={{ provider: 'google', apiKey: 'k' } as any} onChange={() => {}}
            outlineCategory="potholes" outlineLayers={[polygon(20000001, []), polygon(20000002, ['streetlights'])] as any} />);
        await waitFor(() => expect(requested()).toEqual([20000001]));
        expect(api.getMapLayers).not.toHaveBeenCalled();
    });

    it('redraws the asset pucks when the layers arrive or change', async () => {
        const props = { config: { provider: 'google', apiKey: 'k' } as any, onChange: () => {}, outlineCategory: 'potholes' };
        const { rerender } = render(<LocationPicker {...props} customLayers={[]} outlineLayers={[]} />);
        await new Promise(r => setTimeout(r, 50));
        expect(markerLayers()).toHaveLength(0);
        rerender(<LocationPicker {...props} customLayers={[pointLayer(20000005)] as any} outlineLayers={[]} />);
        await waitFor(() => expect(markerLayers()).toHaveLength(1));
        rerender(<LocationPicker {...props} customLayers={[pointLayer(30000005)] as any} outlineLayers={[]} />);
        await waitFor(() => expect(markerLayers()).toHaveLength(2));
        expect(markerLayers()[0].remove).toHaveBeenCalled();
    });

    it('a town form (no outlineLayers) draws its pucks once, at map init, as before', async () => {
        const props = { config: { provider: 'google', apiKey: 'k' } as any, onChange: () => {}, outlineCategory: 'potholes' };
        const { rerender } = render(<LocationPicker {...props} customLayers={[pointLayer(5)] as any} />);
        await waitFor(() => expect(markerLayers()).toHaveLength(1));
        rerender(<LocationPicker {...props} customLayers={[pointLayer(6)] as any} />);
        await new Promise(r => setTimeout(r, 50));
        expect(markerLayers()).toHaveLength(1);
    });
});

describe('region outlines (regional front door)', () => {
    it('draws each region in its own colour, never clickable', async () => {
        const regions = [
            { name: 'Alder', color: '#22c55e', geojson: { type: 'Feature', properties: {}, geometry: null } },
            { name: 'Birch', color: '#38bdf8', geojson: { type: 'Feature', properties: {}, geometry: null } },
        ];
        render(<LocationPicker config={{ provider: 'google', apiKey: 'k' } as any} onChange={() => {}}
            regionOutlines={regions} />);
        const add = fake.map.addGeoJsonLayer as unknown as ReturnType<typeof vi.fn>;
        // Each region: a pale halo underneath, then its own colour on top.
        await waitFor(() => expect(add).toHaveBeenCalledTimes(4));
        expect(add.mock.calls.map((c: any[]) => c[0].data)).toEqual(regions.flatMap(r => [r.geojson, r.geojson]));
        expect(add.mock.calls.map((c: any[]) => c[0].style.strokeColor))
            .toEqual(['#ffffff', '#22c55e', '#ffffff', '#38bdf8']);
        expect(add.mock.calls.every((c: any[]) => c[0].style.clickable === false)).toBe(true);
    });

    it('draws none when not given any', async () => {
        render(<LocationPicker config={{ provider: 'google', apiKey: 'k' } as any} onChange={() => {}} />);
        await new Promise(r => setTimeout(r, 200));
        expect(fake.map.addGeoJsonLayer).not.toHaveBeenCalled();
    });
});
