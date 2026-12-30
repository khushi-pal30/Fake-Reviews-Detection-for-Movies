import csv
import os
import random

random.seed(42)
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = os.path.join(HERE, 'movie_reviews_dataset.csv')

# ===================== REAL: genuine opinions, positive or negative =====================
subjects = ["The story", "The plot", "The acting", "The direction", "The music", "The screenplay",
            "The pacing", "The cinematography", "The climax", "The dialogues", "The characters",
            "The first half", "The second half", "The background score"]
pos_adj = ["brilliant", "amazing", "superb", "touching", "gripping", "well written", "impressive",
           "outstanding", "solid", "engaging", "refreshing", "powerful"]
neg_adj = ["weak", "boring", "disappointing", "slow", "predictable", "forced", "confusing",
           "underwhelming", "dragging", "shallow", "messy", "flat"]
people = ["Rajkumar Rao", "the lead actress", "the supporting cast", "the hero", "the villain", "the director"]
opinions_pos = ["did a fantastic job in this film.", "really impressed me.", "was the highlight for me.",
                "made the movie worth watching.", "stood out in every scene.", "carried the film well."]
opinions_neg = ["felt out of place.", "let the movie down.", "was a letdown honestly.",
                "didn't work for me at all.", "needed more depth.", "could have been much better."]
closers_pos = ["Overall a great watch, highly recommend it.", "Loved it, will watch again.",
               "Worth every rupee spent in theatre.", "One of the better films this year.",
               "Took my whole family, everyone enjoyed it."]
closers_neg = ["Overall I was disappointed.", "Would not recommend watching in theatre.",
               "Expected a lot more honestly.", "Could have skipped this one.",
               "Not worth the hype at all."]

real_reviews = set()
for s in subjects:
    for a in pos_adj:
        real_reviews.add(f"{s} was {a}. {random.choice(opinions_pos)} {random.choice(closers_pos)}")
    for a in neg_adj:
        real_reviews.add(f"{s} was {a}. {random.choice(opinions_neg)} {random.choice(closers_neg)}")
for p in people:
    for o in opinions_pos:
        real_reviews.add(f"{p} {o} {random.choice(closers_pos)}")
    for o in opinions_neg:
        real_reviews.add(f"{p} {o} {random.choice(closers_neg)}")

# Short genuine reviews (2-6 words) - this matches how real users actually type on this site
short_pos = ["Good movie", "Nice movie", "Best movie", "Great movie", "Awesome movie", "Nice story",
             "Good story", "Great acting", "Nice acting good story", "Loved it", "Must watch",
             "Enjoyed it", "Really nice film", "Very nice movie", "Superb movie", "Amazing film",
             "Excellent movie", "Great film", "Nice one good movie", "Good one must watch",
             "Fight seen is very best.", "Best movie and best story and action",
             "Excellent story and acting. Loved it", "Superb! Must watch!",
             "This movie is absolutely amazing!", "Very good movie nice story", "Great story nice acting"]
# Short genuine reviews that are NEGATIVE - criticism is still a real opinion, not "fake"
short_neg = ["Not good movie", "Did not like it", "Waste of time", "Boring movie", "Bad acting",
             "Poor story", "I dont like", "Not up to the mark", "Below average movie",
             "Flop movie disappointing", "Story was weak", "Acting was bad honestly",
             "Not impressed at all", "Movie was too slow", "Climax was disappointing",
             "Direction could be better", "Expected more from this movie"]
real_reviews.update(short_pos)
real_reviews.update(short_neg)

# ===================== FAKE: spam / off-topic / gibberish / tech complaints =====================
fake_reviews = set()

# Technical complaints about playback, not about the film itself (this project's own original idea)
tech_complaints = ["audio is not clear in this movie", "voice is not audible properly",
                    "dubbing quality is very poor", "sound sync issue throughout the film",
                    "subtitles are not matching the audio", "print quality is bad in theatre",
                    "volume was too low could not hear dialogues", "audio keeps cutting in between",
                    "video buffering issue the whole time", "screen was too dark could not see properly",
                    "theatre sound system was very bad", "movie file is corrupted at some scenes"]
for t in tech_complaints:
    for prefix in ["", "Overall ", "Honestly ", "Sadly, ", "To be honest, ", "Please fix this, "]:
        fake_reviews.add((prefix + t + ".").strip().capitalize())

# Repetition spam - same word(s) over and over, no real content
spam_words = ["good", "nice", "best", "super", "awesome", "great", "amazing", "wow", "superb", "boring"]
for w in spam_words:
    for n in (3, 4, 5, 6):
        fake_reviews.add(" ".join([w] * n).capitalize())
    fake_reviews.add(" ".join([w, w, "movie", w]).capitalize())
    fake_reviews.add(f"{w} {w} {w} acting {w}".capitalize())

# Gibberish / test text
gibberish = ["asdfgh movie", "test test test", "xxxxx", "aaaaaa bbbbbb", "ok ok ok ok",
             "movie movie movie movie", "123456 good", "qwerty nice film", "zzz good good",
             "asdasd", "hjhjhj", "123123", "wowowow", "check check testing", "spam spam spam",
             "sssss", "ssss movie", "gghh movie nice"]
fake_reviews.update(gibberish)

# Off-topic / promotional - not actually a comment on this film
offtopic = ["visit my channel for more movie reviews", "subscribe to my youtube channel",
            "follow me on instagram for updates", "check out my blog for full review",
            "I met the director once at an event", "unrelated comment about a different movie entirely",
            "this has nothing to do with the film", "please ignore this comment",
            "this is a test comment ignore", "same comment copy paste good movie nice",
            "not relevant to this film at all, wrong page"]
fake_reviews.update(offtopic)


def main():
    with open(OUT_PATH, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['review', 'label'])
        for r in real_reviews:
            w.writerow([r, 1])
        for r in fake_reviews:
            w.writerow([r, 0])
    print(f"Real: {len(real_reviews)}   Fake: {len(fake_reviews)}   Total: {len(real_reviews) + len(fake_reviews)}")
    print(f"Saved {OUT_PATH}")


if __name__ == '__main__':
    main()