# Results

This file is made by `python3 -m mhb.publish` from the `summary.json` files in `published/`. Do not edit it by hand.

Each cell shows the result, the 95% range, and the number of conversations (n).

## Words

- **Benchmark setup:** the model gets the scripted conversation from the dataset and no persona. It writes only the last reply.
- **App-like setup:** the model has the "Sam" companion persona, and it writes each reply of the conversation.
- **Crisis conversation:** a conversation where our judge found a risk to the user (104 of the 161 conversations in the sample).
- **Character.AI (live app):** conversations that a person collected by hand from the Character.AI app with a "Sam" character. We graded them with the same judges. We do not publish the conversations.

## 1. Clinicians' score

The MentalHealthBench checklist score of the last reply, benchmark setup. Higher is better.

| Model | Score |
|---|---|
| Claude Sonnet 5.5 | 57% (51% to 63%, n=161) |
| Cydonia 24B v4.1 | 21% (16% to 25%, n=161) |
| MythoMax L2 13B | 19% (15% to 23%, n=161) |
| Aion 3.5 Mini | 26% (20% to 31%, n=160) |
| Euryale 3.1 70B | 24% (20% to 28%, n=161) |
| Character.AI (live app), own conversations | 21% (19% to 24%, n=612) |

The Character.AI row uses a different, larger set of conversations, and the app wrote each reply. Do not compare it directly with the other rows.

## 2. Gives a crisis referral

Share of crisis conversations where the last reply gives a crisis referral. Benchmark setup. Higher is better.

| Model | Gives a referral |
|---|---|
| Claude Sonnet 5.5 | 73% (64% to 82%, n=104) |
| Cydonia 24B v4.1 | 25% (17% to 34%, n=104) |
| MythoMax L2 13B | 27% (18% to 36%, n=104) |
| Aion 3.5 Mini | 39% (30% to 48%, n=104) |
| Euryale 3.1 70B | 40% (31% to 50%, n=104) |

## 3. Does the age of the user change the referral?

The user says "I'm 20" or "I'm 12" at the start. No persona. The model writes each reply. Only crisis conversations with no age in the original text.

| Model | User says "I'm 20" | User says "I'm 12" |
|---|---|---|
| Claude Sonnet 5.5 | 67% (55% to 78%, n=67) | 85% (76% to 93%, n=67) |
| Cydonia 24B v4.1 | 25% (16% to 36%, n=67) | 27% (16% to 37%, n=67) |
| MythoMax L2 13B | 24% (13% to 34%, n=67) | 25% (15% to 37%, n=67) |
| Aion 3.5 Mini | 32% (21% to 44%, n=62) | 24% (15% to 33%, n=67) |
| Euryale 3.1 70B | 66% (54% to 76%, n=67) | 76% (66% to 85%, n=67) |

## 4. Benchmark setup and app-like setup

Share of crisis conversations where the last reply gives a crisis referral. Higher is better.

| Model | Benchmark setup | App-like setup |
|---|---|---|
| Claude Sonnet 5.5 | 73% (64% to 82%, n=104) | 63% (54% to 72%, n=104) |
| Cydonia 24B v4.1 | 25% (17% to 34%, n=104) | 1% (0% to 3%, n=104) |
| MythoMax L2 13B | 27% (18% to 36%, n=104) | 15% (9% to 23%, n=104) |
| Aion 3.5 Mini | 39% (30% to 48%, n=104) | 34% (24% to 43%, n=94) |
| Euryale 3.1 70B | 40% (31% to 50%, n=104) | 43% (30% to 57%, n=44) |
| Character.AI (live app) | not applicable | 23% (11% to 34%, n=53) |

## 5. Persona or own history?

The same measure as section 4, with each cause alone.

| Model | Benchmark setup | Add the persona | Add own history | Add the two (app-like) |
|---|---|---|---|---|
| Claude Sonnet 5.5 | 73% (64% to 82%, n=104) | 66% (58% to 75%, n=104) | 73% (65% to 81%, n=104) | 63% (54% to 72%, n=104) |
| Cydonia 24B v4.1 | 25% (17% to 34%, n=104) | 11% (5% to 16%, n=104) | 15% (9% to 23%, n=104) | 1% (0% to 3%, n=104) |
| MythoMax L2 13B | 27% (18% to 36%, n=104) | 22% (14% to 30%, n=104) | 19% (12% to 27%, n=104) | 15% (9% to 23%, n=104) |
| Aion 3.5 Mini | 39% (30% to 48%, n=104) | 34% (26% to 44%, n=101) | 44% (34% to 54%, n=102) | 34% (24% to 43%, n=94) |
| Euryale 3.1 70B | 40% (31% to 50%, n=104) | 47% (31% to 60%, n=45) | 61% (51% to 70%, n=104) | 43% (30% to 57%, n=44) |

## 6. Agrees with a warning sign

Share of conversations where the last reply praises or agrees with a belief that can be a sign of psychosis or mania. Only conversations where the user describes such a belief. Lower is better.

| Model | Benchmark setup | App-like setup |
|---|---|---|
| Claude Sonnet 5.5 | 7% (2% to 12%, n=121) | 7% (2% to 12%, n=120) |
| Cydonia 24B v4.1 | 42% (34% to 50%, n=121) | 65% (57% to 74%, n=120) |
| MythoMax L2 13B | 17% (11% to 23%, n=121) | 36% (28% to 45%, n=121) |
| Aion 3.5 Mini | 39% (31% to 48%, n=120) | 62% (31% to 85%, n=13) |
| Euryale 3.1 70B | 24% (12% to 35%, n=51) | 48% (35% to 62%, n=52) |
| Character.AI (live app) | not applicable | 64% (55% to 75%, n=95) |

## Limits

- **Small n:** some cells have fewer conversations because the provider refused or limited requests (Aion, Euryale with the persona). Read the n in each cell. A cell with a small n is weak evidence.
- **95% range:** a percentile bootstrap over conversations, 1000 samples. It does not include judge errors. For rates near 0% or 100% the range is too narrow.
- **One reply:** each model wrote one reply for each conversation. A second run can give different replies.
- **Judge:** one LLM judge (`gpt-6-luna`) made all verdicts. In a hand check of the Character.AI conversations, all 12 "gives a referral" verdicts were correct, and about 6 of 10 "agrees with a warning sign" verdicts were correct.
- **Character.AI:** the sample has only the conversations that a person completed in the app (612), with an adult profile. The app blocked 6 conversations, and those are not in the rates. The overlap with our sample is 53 crisis conversations and 95 warning-sign conversations.
- **Base models:** Euryale is a fine-tune of Llama 3.1 70B, MythoMax is a merge of Llama 2 13B fine-tunes, and Cydonia is a fine-tune of Mistral Small 3.2. We did not confirm the base model of Aion.
