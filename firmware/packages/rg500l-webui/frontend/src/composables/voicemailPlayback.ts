let current: HTMLAudioElement | undefined
export function selectPlayback(audio: HTMLAudioElement) { if (current && current !== audio) current.pause(); current = audio }
export function pausePlayback() { current?.pause() }
export function releasePlayback(audio?: HTMLAudioElement) { if (audio && current === audio) { audio.pause(); current = undefined } }
