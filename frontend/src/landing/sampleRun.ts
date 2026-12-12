// Sample run with made-up data, for illustration (the "Inside the product" preview).
// The preview renders entirely from one object in this shape; the backend can paste its own.

export type Reaction = 'buy' | 'share' | 'ignore';

export interface RunIdea {
  name: string;
  research: string;
  feasibility: string;
  crowd: number; // 0–1
  jev: number; // 0–10
  fitness: number; // 0–1
  last_gen: number; // last generation the idea was alive in; the survivor reaches `rounds`
}

export interface RunTwin {
  id: string;
  name: string;
  age: number;
  city: string;
  node: string;
  reaction: Reaction;
  quote: string;
}

export interface RunAd {
  id: string;
  idea: string;
  headline: string;
  crowd: number;
  fate: 'kept' | 'cut' | 'won';
}

export interface RunData {
  id: string;
  product: string;
  segment: string;
  rounds: number;
  ideas: RunIdea[];
  crowd: RunTwin[];
  ad_rounds: { name: string; ads: RunAd[] }[];
  winner: { ad_id: string; headline: string; media: string; verdict: string };
}

export const SAMPLE_RUN: RunData = {
  id: 'run_14',
  product: 'Oat-based energy drink',
  segment: 'UK students 18–24',
  rounds: 3,
  ideas: [
    { name: 'Exam-week bundle', research: 'A three-can pack sold in the two weeks before exams.', feasibility: 'Pass. Lands on the exact week this group feels most tired. The cheapest idea to pilot on campus.', crowd: 0.78, jev: 8.4, fitness: 0.81, last_gen: 3 },
    { name: 'Library-hours subscription', research: 'A monthly plan with a can waiting at the library café during late opening.', feasibility: 'Weak. Needs a deal with every library café, and most students only study late in exam season.', crowd: 0.41, jev: 4.9, fitness: 0.44, last_gen: 0 },
    { name: 'Oat Rush cans', research: 'A single 250 ml can under its own sub-brand, sold in corner shops near campus.', feasibility: 'Pass. Easy to stock, but the crowd mixed it up with existing oat milks.', crowd: 0.69, jev: 6.1, fitness: 0.66, last_gen: 1 },
    { name: 'Campus vending pilot', research: 'Twenty machines across three campuses, priced under the big brands.', feasibility: 'Borderline. Vending contracts are locked for most of the year.', crowd: 0.52, jev: 4.2, fitness: 0.48, last_gen: 0 },
    { name: 'Flavour-vote drops', research: 'Students vote on the next flavour; the winner ships as a limited run.', feasibility: 'Pass. Strong for sharing, slower to turn into sales.', crowd: 0.76, jev: 7.0, fitness: 0.74, last_gen: 2 },
    { name: 'Night-bus sampling', research: 'Free cans handed out on night-bus routes after 11 pm.', feasibility: 'Fail. Council permits rule it out on most routes.', crowd: 0.35, jev: 2.6, fitness: 0.31, last_gen: 0 },
    { name: 'Gym-bag sachets', research: 'Powder sachets to mix with water, sold through campus gyms.', feasibility: 'Pass. Reaches the gym regulars, not the wider group.', crowd: 0.58, jev: 6.5, fitness: 0.61, last_gen: 1 },
    { name: 'Refill pouches', research: 'Concentrate pouches to refill a branded bottle.', feasibility: 'Weak. The crowd liked the idea, but not enough to change habits.', crowd: 0.4, jev: 3.8, fitness: 0.39, last_gen: 0 },
  ],
  crowd: [
    { id: 'tw_01', name: 'Amira', age: 19, city: 'Leeds', node: 'node 48213', reaction: 'buy', quote: 'Exam week is exactly when I need it.' },
    { id: 'tw_02', name: 'Josh', age: 21, city: 'Bristol', node: 'node 10277', reaction: 'buy', quote: 'Three cans for the price of two coffees? Yes.' },
    { id: 'tw_03', name: 'Priya', age: 20, city: 'Manchester', node: 'node 33841', reaction: 'buy', quote: 'I like that it is oat-based, my stomach hates the usual stuff.' },
    { id: 'tw_04', name: 'Callum', age: 22, city: 'Glasgow', node: 'node 59102', reaction: 'buy', quote: 'Would grab one on the way into the library.' },
    { id: 'tw_05', name: 'Sofia', age: 18, city: 'London', node: 'node 77420', reaction: 'buy', quote: 'First-year exams are scary. This feels made for them.' },
    { id: 'tw_06', name: 'Ethan', age: 23, city: 'Nottingham', node: 'node 21958', reaction: 'buy', quote: 'Cheaper than what I buy now, so why not.' },
    { id: 'tw_07', name: 'Hana', age: 20, city: 'Sheffield', node: 'node 40316', reaction: 'buy', quote: 'The bundle makes it feel like a plan, not a habit.' },
    { id: 'tw_08', name: 'Liam', age: 19, city: 'Cardiff', node: 'node 66589', reaction: 'buy', quote: 'Would buy it for my flat, honestly.' },
    { id: 'tw_09', name: 'Zara', age: 21, city: 'Birmingham', node: 'node 15730', reaction: 'buy', quote: 'Crash never is a big claim. I would test it.' },
    { id: 'tw_10', name: 'Oliver', age: 24, city: 'Edinburgh', node: 'node 82164', reaction: 'buy', quote: 'Masters deadlines, same problem. In.' },
    { id: 'tw_11', name: 'Maya', age: 20, city: 'Newcastle', node: 'node 29475', reaction: 'buy', quote: 'Good price, good timing.' },
    { id: 'tw_12', name: 'Kofi', age: 22, city: 'London', node: 'node 51807', reaction: 'share', quote: 'Sending this to my course group chat.' },
    { id: 'tw_13', name: 'Ellie', age: 19, city: 'York', node: 'node 70392', reaction: 'share', quote: 'The line is funny. My housemates will love it.' },
    { id: 'tw_14', name: 'Ravi', age: 21, city: 'Leicester', node: 'node 36628', reaction: 'share', quote: 'Not for me, but my sister is in exam season.' },
    { id: 'tw_15', name: 'Grace', age: 20, city: 'Exeter', node: 'node 94051', reaction: 'share', quote: 'Would repost it before finals.' },
    { id: 'tw_16', name: 'Tom', age: 23, city: 'Liverpool', node: 'node 12846', reaction: 'share', quote: 'Feels like a meme waiting to happen.' },
    { id: 'tw_17', name: 'Nadia', age: 18, city: 'Bath', node: 'node 63519', reaction: 'ignore', quote: 'I do not drink energy drinks at all.' },
    { id: 'tw_18', name: 'Sam', age: 24, city: 'Brighton', node: 'node 87203', reaction: 'ignore', quote: 'Already finished exams, so it misses me.' },
    { id: 'tw_19', name: 'Leah', age: 22, city: 'Belfast', node: 'node 25964', reaction: 'ignore', quote: 'Coffee person, sorry.' },
    { id: 'tw_20', name: 'Arjun', age: 19, city: 'Coventry', node: 'node 48870', reaction: 'ignore', quote: 'Scrolled past it, to be honest.' },
  ],
  ad_rounds: [
    {
      name: 'Round 1',
      ads: [
        { id: '1A', idea: 'Exam-week bundle', headline: 'Three cans. Two weeks. One timetable.', crowd: 0.74, fate: 'kept' },
        { id: '1B', idea: 'Flavour-vote drops', headline: 'You pick the flavour. We pick up the tab.', crowd: 0.7, fate: 'kept' },
        { id: '1C', idea: 'Oat Rush cans', headline: 'Oats, but make it 2 a.m.', crowd: 0.63, fate: 'kept' },
        { id: '1D', idea: 'Gym-bag sachets', headline: 'Fits next to your trainers.', crowd: 0.57, fate: 'kept' },
        { id: '1E', idea: 'Library-hours subscription', headline: 'Open late. So are you.', crowd: 0.42, fate: 'cut' },
        { id: '1F', idea: 'Night-bus sampling', headline: 'Last bus, first sip.', crowd: 0.29, fate: 'cut' },
      ],
    },
    {
      name: 'Round 2',
      ads: [
        { id: '2A', idea: 'Exam-week bundle', headline: 'Revise harder. Sleep later.', crowd: 0.77, fate: 'kept' },
        { id: '2B', idea: 'Flavour-vote drops', headline: 'Vote with your mouth.', crowd: 0.72, fate: 'kept' },
        { id: '2C', idea: 'Oat Rush cans', headline: 'The 9 a.m. lecture survival kit.', crowd: 0.64, fate: 'cut' },
        { id: '2D', idea: 'Gym-bag sachets', headline: 'Shake it before the squat rack.', crowd: 0.58, fate: 'cut' },
      ],
    },
    {
      name: 'Round 3',
      ads: [
        { id: '3A', idea: 'Exam-week bundle', headline: 'Exams end. Oats stay.', crowd: 0.75, fate: 'cut' },
        { id: '3B', idea: 'Flavour-vote drops', headline: 'Your flavour, on every shelf.', crowd: 0.71, fate: 'cut' },
        { id: '3C', idea: 'Exam-week bundle', headline: 'Revise harder. Crash never.', crowd: 0.78, fate: 'won' },
      ],
    },
  ],
  winner: {
    ad_id: '3C',
    headline: 'Revise harder. Crash never.',
    media: 'fal visual + PolyAI 15 s voice',
    verdict: 'Lands on the exact week this group feels most tired. The cheapest idea to pilot on campus.',
  },
};
