// pdfjs-dist 6.x assumes the Iterator Helpers global exists, then polyfills
// Iterator.prototype.join. Older Chromium builds lack Iterator entirely.
if (typeof globalThis.Iterator !== 'function') {
    globalThis.Iterator = function Iterator() {
        throw new TypeError('Abstract class');
    };
    globalThis.Iterator.prototype = {};
}
