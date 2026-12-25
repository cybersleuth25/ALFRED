/**
 * The line on screen while nobody is talking. Picked afresh each time the page opens (and as the day moves on),
 * because the same "Good evening, sir." every time is a sign on a door, not a person.
 */
const LINES = {
  night: ['Still up, {h}?', 'It’s late, {h}.', 'Quiet hours, {h}.', 'Can’t sleep, {h}?'],
  morning: ['Good morning, {h}.', 'Morning, {h}. Sleep well?', 'A new day, {h}.', 'Morning. Eaten yet, {h}?'],
  afternoon: ['Good afternoon, {h}.', 'How’s the day going, {h}?', 'Here when you want me, {h}.', 'Had lunch, {h}?'],
  evening: ['Good evening, {h}.', 'How was your day, {h}?', 'There you are, {h}.', 'Long day, {h}?'],
};

const roll = Math.floor(Math.random() * 1000);

export function greeting(honorific: string) {
  const now = new Date().getHours();
  const lines = LINES[now < 5 || now >= 23 ? 'night' : now < 12 ? 'morning' : now < 17 ? 'afternoon' : 'evening'];
  return lines[roll % lines.length].replace('{h}', honorific);
}
