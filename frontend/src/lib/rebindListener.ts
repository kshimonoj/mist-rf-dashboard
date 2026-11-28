/**
 * callback ref 用の「要素が付くたびにイベントリスナーを付け直す」関数を作る（純関数）。
 *
 * m3e-switch はナビの折りたたみ⇔展開で作り直される。最初の要素にだけリスナーを
 * 付けると、作り直した後のスイッチを押しても何も起きない（マスク ON にしても実名が
 * 出たまま残る）。React の callback ref は要素が外れると null、付くと新しい要素で
 * 呼ばれるので、そのたびに前の要素から外して新しい要素に付ける。
 *
 * ハンドラは呼び出し時に getHandler() で取り直す（描画ごとに変わる関数でも最新を呼ぶ）。
 * このファイルは他のモジュールを import しない（`node --test` から直接読むため）。
 */
export function createRebindingRef(
  eventName: string,
  getHandler: () => () => void,
): (el: EventTarget | null) => void {
  let detach: (() => void) | null = null;
  return (el) => {
    detach?.();
    detach = null;
    if (!el) return;
    const listener = () => getHandler()();
    el.addEventListener(eventName, listener);
    detach = () => el.removeEventListener(eventName, listener);
  };
}
