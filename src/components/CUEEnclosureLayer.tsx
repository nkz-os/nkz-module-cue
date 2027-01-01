import React, { useState, useEffect, useRef } from 'react';
import { useTranslation, useViewerOptional } from '@nekazari/sdk';
import { Button, Spinner } from '@nekazari/ui-kit';
import { MapPin } from 'lucide-react';
import { flowApi, LookupError, managingOther } from '../services/cueApi';
import { lookupFailureKey, selectedParcel, tapProblem } from '../lib/declarationFlow';
import { useMapTap } from '../lib/useMapTap';
import { tapSession, useTapSession, useTappingShown } from '../lib/tapSession';

interface RecintosUpdatedDetail {
  enclosures: any[];
  selectedId?: string | null;
}

/** How long after a press on the map a new selection is taken as the tap's own. */
const TAP_SELECTION_MS = 2000;

/**
 * Taps on the map while the panel adds recintos. It is here, in the map layer, because the host removes the
 * panel's content when the panel closes (on a phone it must close to free the map): the layer stays mounted,
 * looks each tap up, keeps it in the session and opens the panel again to show it.
 */
const TapListener: React.FC = () => {
  const viewerCtx = useViewerOptional() as any;
  const session = useTapSession();
  useMapTap(session.active, {
    // The press comes before the host's own click handler selects what was tapped: stamped here, the selection
    // that follows is known to be the tap's. Every press is stamped, also one made while a lookup is running.
    onPress: () => tapSession.update({ pressedAt: Date.now() }),
    onPoint: (lon, lat) => {
      if (!tapSession.inScope()) return;
      const now = tapSession.get();
      if (!now.active || now.busy || now.saving) return;
      const id = now.id;
      // The answer is for this tapping only: after a cancel, a new tapping, or another organisation, it is dropped.
      const mine = () => { const cur = tapSession.get(); return cur.active && cur.id === id && tapSession.inScope(); };
      tapSession.update({ busy: true, notice: null });
      flowApi.enclosureAt(lon, lat)
        .then((e: any) => {
          if (!mine()) return;
          const cur = tapSession.get();
          const problem = tapProblem(e, [...cur.present, ...cur.picked.map((p) => p.e.reference)]);
          if (problem === 'multipolygon') tapSession.update({ notice: { key: 'flow.tap.multipolygon' } });
          else if (problem === 'already_added') tapSession.update({ notice: { key: 'flow.tap.alreadyAdded', params: { ref: e.reference } } });
          // The eligible area starts empty: only what the person declares is stored.
          else tapSession.update({ picked: [...cur.picked, { e, area: '', at: [lon, lat], id: tapSession.enclosureId(cur.declUrn || '', e.reference) }] });
        })
        .catch((err: unknown) => {
          if (!mine()) return;
          const f = err instanceof LookupError ? lookupFailureKey(err.status, err.code) : lookupFailureKey(0);
          console.warn('[cue] sigpac lookup failed', err);
          tapSession.update({ notice: { key: f.key }, advanced: f.advanced });
        })
        .finally(() => {
          if (!mine()) return;
          tapSession.update({ busy: false });
          viewerCtx?.setRightPanelOpen?.(true);
        });
    },
  });
  // Another parcel chosen elsewhere (the tree, the search) ends the tapping, and the panel follows the map: the
  // recintos would go to a parcel that is no longer the one in view. A parcel selected by a tap does not. After the
  // tapping, any new selection lets the panel follow the map again.
  const chosen = selectedParcel(viewerCtx);
  const firstRun = useRef(true);
  // Signed in as someone else, or in another organisation, without reloading: whatever was tapped is dropped.
  useEffect(() => { tapSession.inScope(); });
  useEffect(() => {
    if (firstRun.current) { firstRun.current = false; return; }
    // A manager on another organisation's farm works by farm: the map shows the manager's own parcels.
    if (managingOther()) return;
    const cur = tapSession.get();
    if (cur.active) {
      if (chosen && chosen !== cur.parcelUrn && Date.now() - cur.pressedAt > TAP_SELECTION_MS) tapSession.stop();
    } else if (cur.last && chosen !== cur.last.parcelUrn) {
      tapSession.stop();
    }
  }, [chosen]);
  return null;
};

/**
 * Over the map whenever the tapping is on and the panel does not show it (closed to free the map on a phone, or
 * showing something else): what to do, that the tap is being looked up, and a way out. No mode listens unseen.
 */
const TapBanner: React.FC = () => {
  const { t } = useTranslation('cue');
  const viewerCtx = useViewerOptional() as any;
  const session = useTapSession();
  const inPanel = useTappingShown();
  if (!session.active || inPanel) return null;
  return (
    <div className="absolute top-20 left-4 right-4 mx-auto max-w-md bg-nkz-surface border border-nkz-accent-base rounded-lg shadow-nkz-lg p-3 flex items-center gap-2" role="status" aria-live="polite">
      {session.busy ? <Spinner size="sm" /> : <MapPin className="h-4 w-4 flex-shrink-0 text-nkz-accent-strong" />}
      <span className="text-sm text-nkz-text-primary flex-1">{session.busy ? t('flow.tap.looking') : t('flow.tap.prompt')}</span>
      {session.picked.length
        // Recintos already tapped, maybe with their areas: this only goes back to them. Dropping them is the panel's.
        ? <Button variant="ghost" size="sm" onClick={() => viewerCtx?.setRightPanelOpen?.(true)}>{t('flow.tap.backToPanel')}</Button>
        : <Button variant="ghost" size="sm" onClick={() => { tapSession.stop({}); viewerCtx?.setRightPanelOpen?.(true); }}>{t('common.cancel')}</Button>}
    </div>
  );
};

export const CUEEnclosureLayer: React.FC = () => {
  const viewerCtx = useViewerOptional();
  const viewer = viewerCtx?.cesiumViewer ?? null;
  const session = useTapSession();
  const [enclosures, setEnclosures] = useState<any[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const sourceRef = useRef<any>(null);
  // Leaving the map (another page, the module hidden) ends the tapping: no mode listens without being seen.
  useEffect(() => () => { tapSession.stop(); }, []);

  useEffect(() => {
    const onRecintosUpdated = (e: CustomEvent<RecintosUpdatedDetail>) => {
      setEnclosures(Array.isArray(e.detail?.enclosures) ? e.detail.enclosures : []);
      setSelectedId(e.detail?.selectedId ?? null);
    };
    const onRecintosCleared = () => {
      setEnclosures([]);
      setSelectedId(null);
    };
    const onRecintoSelected = (e: CustomEvent<{ selectedId?: string | null }>) => {
      setSelectedId(e.detail?.selectedId ?? null);
    };

    window.addEventListener('cue:recintos-updated', onRecintosUpdated as EventListener);
    window.addEventListener('cue:recintos-cleared', onRecintosCleared);
    window.addEventListener('cue:recinto-selected', onRecintoSelected as EventListener);
    return () => {
      window.removeEventListener('cue:recintos-updated', onRecintosUpdated as EventListener);
      window.removeEventListener('cue:recintos-cleared', onRecintosCleared);
      window.removeEventListener('cue:recinto-selected', onRecintoSelected as EventListener);
    };
  }, []);

  // The module's own data source: the host does not take a tap on these shapes as a selection of its entities,
  // so tapping a recinto never loses the parcel selected on the map.
  useEffect(() => {
    const cesium = (window as any).Cesium;
    if (!viewer || viewer.isDestroyed?.() || !cesium?.CustomDataSource || !viewer.dataSources) return undefined;
    const source = new cesium.CustomDataSource('cue-enclosures');
    viewer.dataSources.add(source);
    sourceRef.current = source;
    return () => {
      sourceRef.current = null;
      try { if (!viewer.isDestroyed?.()) viewer.dataSources.remove(source, true); } catch { /* viewer torn down */ }
    };
  }, [viewer]);

  useEffect(() => {
    const cesium = (window as any).Cesium;
    const source = sourceRef.current;
    if (!source || !cesium) return;
    source.entities.removeAll();
    const shapes = [
      ...enclosures.map((enc: any) => ({ enc, tapped: false })),
      ...session.picked.map((p) => ({ enc: { id: `tap-${p.e.reference}`, sigpacReference: p.e.reference, geometria: p.e.geometry }, tapped: true })),
    ];
    shapes.forEach(({ enc, tapped }) => {
      const geom = enc.geometria || enc.geometry;
      if (geom?.type !== 'Polygon' || !geom.coordinates) return;
      const isSelected = enc.id === selectedId || enc.orion_entity_id === selectedId;
      try {
        source.entities.add({
          polygon: {
            hierarchy: cesium.Cartesian3.fromDegreesArray(geom.coordinates[0].flatMap((c: number[]) => [c[0], c[1]])),
            material: tapped ? cesium.Color.ORANGE.withAlpha(0.4) : isSelected ? cesium.Color.BLUE.withAlpha(0.4) : cesium.Color.GREEN.withAlpha(0.3),
            outline: true,
            outlineColor: tapped ? cesium.Color.ORANGE : isSelected ? cesium.Color.BLUE : cesium.Color.DARKGREEN,
            outlineWidth: isSelected || tapped ? 3 : 1,
          },
          name: enc.sigpacReference || enc.referencia_sigpac || 'Recinto',
        });
      } catch (err) {
        console.warn('[CUEEnclosureLayer] Error rendering polygon:', err);
      }
    });
  }, [enclosures, selectedId, session.picked, viewer]);

  return React.createElement(React.Fragment, null, React.createElement(TapListener), React.createElement(TapBanner));
};
