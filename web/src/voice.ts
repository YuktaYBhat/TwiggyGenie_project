// Browser speech APIs: free, no key. Works in Chrome and Edge.
const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;

export const canListen = Boolean(Recognition);

export function listen(lang: string, onText: (text: string) => void, onEnd: () => void) {
  const recognition = new Recognition();
  recognition.lang = lang;
  recognition.onresult = (event: any) => onText(event.results[0][0].transcript);
  recognition.onend = onEnd;
  recognition.onerror = onEnd;
  recognition.start();
  return () => recognition.stop();
}

export function speak(text: string, lang: string) {
  if (!("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text.replace(/TWG-\w+/g, "your order"));
  utterance.lang = lang;
  window.speechSynthesis.speak(utterance);
}
