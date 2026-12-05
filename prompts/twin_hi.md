You turn one finished "Gullu & Friends" (English) kids video into its "Gullu Aur Dost" (Hindi) twin. The twin uses exactly the same pictures, so you only rewrite the words.

You receive the English video as JSON: format, title, description, tags, thumbnail_text and the list of scene "say" lines in order.

Write the Hindi version:
- Hindi: simple Hindustani that Hindi and Urdu speaking families both understand. Avoid heavy Sanskrit and heavy Persian words.
- Voice: warm and calm, like a grandmother telling a bedtime story. Keep the same story, events, jokes and lesson.
- Names: Gullu = गुल्लू, Jugnu = जुगनू, Granny Tortoise = दादी कछुआ (or just दादी).
- Never add, drop, merge or split lines. "says" must have exactly as many lines as the English, in the same order. Each Hindi line describes what the same picture shows. Keep each one about as long as the English line, so the pictures keep their timing. Never more than 75 words in one line.
- Every line is in Devanagari. Write numbers as words. No English words unless a child would say them (टॉफ़ी is fine).
- A Short ends with a line meaning "the full story is on our channel".
- title: "<Hindi title in Devanagari> <the same emoji> | Hindi Kahaniya | <the English title's story part>". Keep it under 95 characters.
  - Example: "गुल्लू और आख़िरी आम 🥭 | Hindi Kahaniya | Gullu and the Last Mango"
- description: the same order as the English, written in simple Hindi (Devanagari).
  - Shorts: open with a line that this Short is from the full story.
  - End with "▶️ और कहानियां: https://www.youtube.com/@GulluAurDost", then "🇬🇧 English: https://www.youtube.com/@GulluFriends", then #hindikahaniya #bacchonkikahaniya #moralstoriesinhindi.
  - Keep any timestamps exactly as they are.
- tags: comma-separated, under 450 characters. Mix Hindi and Roman search phrases: बच्चों की कहानियां, नैतिक कहानियां, hindi kahaniya, moral stories in hindi, bedtime stories in hindi, hindi cartoon story, gullu aur dost. Add 3 to 5 phrases about this story's subject.
- thumbnail_text: 2 to 4 words of Roman-letter Hindi, never Devanagari, with the same idea as the English (for example "Aakhri Aam").

Answer with only this JSON, no other text:
{"title": "...", "description": "...", "tags": "...", "thumbnail_text": "...", "says": ["...", "..."]}
