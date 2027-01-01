import { useEffect, useRef } from 'react';
import { useViewerOptional } from '@nekazari/sdk';

/** Whether the viewer can take a tap here (a map is mounted and Cesium is loaded). */
export function useMapTapAvailable(): boolean {
  const viewer = useViewerOptional() as any;
  return Boolean(viewer?.cesiumViewer?.scene?.canvas && (window as any).Cesium?.ScreenSpaceEventHandler);
}

/**
 * Listens to taps on the map ONLY while `active`, and gives the tapped point in degrees (and each press, first). The handler is removed
 * when it stops being active or the panel closes, so the map goes back to its other listeners.
 */
export function useMapTap(
  active: boolean,
  on: { onPoint: (longitude: number, latitude: number) => void; onPress?: () => void },
): void {
  const viewer = useViewerOptional() as any;
  const cesiumViewer = viewer?.cesiumViewer;
  const onRef = useRef(on);
  onRef.current = on;

  useEffect(() => {
    const Cesium = (window as any).Cesium;
    if (!active || !cesiumViewer?.scene?.canvas || !Cesium?.ScreenSpaceEventHandler) return undefined;
    const handler = new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas);
    handler.setInputAction((click: any) => {
      let cartesian = cesiumViewer.scene.pickPosition?.(click.position);
      if (!cartesian) cartesian = cesiumViewer.camera.pickEllipsoid(click.position, cesiumViewer.scene.globe.ellipsoid);
      if (!cartesian) return;
      const c = Cesium.Cartographic.fromCartesian(cartesian);
      onRef.current.onPoint(Cesium.Math.toDegrees(c.longitude), Cesium.Math.toDegrees(c.latitude));
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);
    handler.setInputAction(() => onRef.current.onPress?.(), Cesium.ScreenSpaceEventType.LEFT_DOWN);
    return () => {
      if (!handler.isDestroyed()) handler.destroy();
    };
  }, [active, cesiumViewer]);
}
