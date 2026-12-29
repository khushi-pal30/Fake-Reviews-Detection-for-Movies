import sys
import os

import joblib
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer  # pyright: ignore[reportMissingModuleSource]
from sklearn.linear_model import LogisticRegression  # pyright: ignore[reportMissingModuleSource]
from sklearn.model_selection import train_test_split  # pyright: ignore[reportMissingModuleSource]
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, confusion_matrix  # pyright: ignore[reportMissingModuleSource]

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATASET = os.path.join(HERE, 'fake_reviews_dataset.csv')


def load_dataset(path):
    df = pd.read_csv(path)

    text_col = next((c for c in ('text_', 'review', 'text') if c in df.columns), None)
    label_col = next((c for c in ('label', 'fake') if c in df.columns), None)
    if text_col is None or label_col is None:
        raise SystemExit(f"Could not find a text/label column in {path}. Columns found: {list(df.columns)}")

    def to_binary(v):
        s = str(v).strip().lower()
        if s in ('or', 'real', '1'):
            return 1
        if s in ('cg', 'fake', '0'):
            return 0
        return None

    df = df.dropna(subset=[text_col, label_col])
    df['label_num'] = df[label_col].map(to_binary)
    df = df.dropna(subset=['label_num'])
    return df[text_col].astype(str), df['label_num'].astype(int)


def main():
    dataset_path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DATASET
    if not os.path.exists(dataset_path):
        raise SystemExit(
            f"Dataset not found at {dataset_path}\n"
            "Put your training CSV there, or pass its path: python review/train_model.py path/to/file.csv"
        )

    X, y = load_dataset(dataset_path)
    print(f"Loaded {len(X)} labeled reviews from {dataset_path}")
    print(f"  Real: {(y == 1).sum()}   Fake: {(y == 0).sum()}")

    # --- Step 1: measure how good the model really is, on data it has never seen ---
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y)

    vectorizer = TfidfVectorizer(max_features=5000, stop_words='english')
    X_train_vec = vectorizer.fit_transform(X_train)
    X_test_vec = vectorizer.transform(X_test)

    model = LogisticRegression(max_iter=1000)
    model.fit(X_train_vec, y_train)
    preds = model.predict(X_test_vec)

    print("\n--- Evaluation on held-out test data ---")
    print(f"Accuracy:  {accuracy_score(y_test, preds):.3f}")
    print(f"Precision: {precision_score(y_test, preds):.3f}")
    print(f"Recall:    {recall_score(y_test, preds):.3f}")
    print(f"F1-score:  {f1_score(y_test, preds):.3f}")
    cm = confusion_matrix(y_test, preds)
    print("Confusion matrix [ [TN FP] [FN TP] ]:")
    print(cm)

    # --- Step 2: now that we know how good it is, retrain on ALL the data ---
    # (no held-out test needed anymore - more training data = a better model to ship)
    final_vectorizer = TfidfVectorizer(max_features=5000, stop_words='english')
    X_all_vec = final_vectorizer.fit_transform(X)
    final_model = LogisticRegression(max_iter=1000)
    final_model.fit(X_all_vec, y)

    joblib.dump(final_model, os.path.join(HERE, 'fake_review_model.pkl'))
    joblib.dump(final_vectorizer, os.path.join(HERE, 'vectorizer.pkl'))
    print(f"\nSaved {os.path.join(HERE, 'fake_review_model.pkl')}")
    print(f"Saved {os.path.join(HERE, 'vectorizer.pkl')}")
    print("(The accuracy above is from the held-out test split, not this final full-data model -")
    print(" that's the honest number; the final model is only stronger for having more training data.)")


if __name__ == '__main__':
    main()