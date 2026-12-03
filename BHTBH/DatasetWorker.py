from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import os
import math
import DatasetWorkerHelpers

# ======================================================================
# METADATA (only contains metadata of disease folder)
# ======================================================================
@dataclass(frozen=True)
class DiseasePaths:
    """
    Metadata of one disease folder: knows where everything lives, nothing else.
    Constructed by DatasetWorker, which validates the disease name.
    """
    dataset_path: Path
    disease_name: str

    @property
    def disease_folder(self) -> Path:
        return self.dataset_path / self.disease_name

    @property
    def cases_csv(self) -> Path:
        return self.disease_folder / f"cases.csv"

    @property
    def image_metadata(self) -> Path:
        return self.disease_folder / "image_metadata.json"

    @property
    def result_json(self) -> Path:
        return self.disease_folder / f"{self.disease_name}_result.json"


# ======================================================================
# WORKER (Singleton, mounted on exactly 1 folder at a time, contains porcelain functions)
# ======================================================================
class DatasetWorker:
    """
    Singleton worker that operates on one dataset at a time.

    Do not instantiate directly; use mount_worker(dataset_name).

    A successful mount guarantees that every disease folder contains
    <disease>_cases.csv (a plain cases.csv is renamed during the mount).

    Attributes:
        DATASET_PATH: Path to the currently mounted dataset folder.
        DISEASES: Sorted list of disease folder names in the mounted dataset.
    """
    ROOT = Path(__file__).resolve().parent  # datasets live next to this file

    def __init__(self, dataset_name: str):
        """Don't call directly; use DatasetWorker.mount(). Only stores the name."""
        self.DATASET_NAME = dataset_name
        self.DATASET_PATH: Path | None = None
        self.DISEASES: dict[str, str | None] = {}
        self._closed = False


    # ======================================================================
    # PLUMBING (not meant to be called by notebook)
    # ======================================================================
    def close(self) -> None:
        self._closed = True

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("This DatasetWorker was destroyed; call mount_worker() again.")

    def _configure(self) -> None:
        """Defines the object variables from the dataset name."""
        self.DATASET_PATH = self.ROOT / self.DATASET_NAME

        # ---Normalize disease names---

        # Fetch folder diseases
        folder_diseases = sorted(item.name
            for item in self.DATASET_PATH.iterdir()
            if item.is_dir() and not item.name.startswith(".")
        )

        # Attempt to read normalized_diseases.csv
        normalized_csv_path = self.DATASET_PATH / "normalized_diseases.csv"
        df = DatasetWorkerHelpers.read_csv(normalized_csv_path)

        file_is_readable = (
            df is not None
            and {"disease", "normalized_name"} <= set(df.columns)
        )

        # Return disease mapping (key: folder_disease; value: normalized_name)
        if file_is_readable and sorted(df["disease"]) == folder_diseases:
            lookup = dict(zip(df["disease"], df["normalized_name"]))
            self.DISEASES = {d: lookup[d] for d in folder_diseases}
            return

        # Missing, unreadable, or out-of-date file: rebuild it from the API
        self.DISEASES = {d: DatasetWorkerHelpers.find_standardized_disease_name(d) for d in folder_diseases}

        try:
            pd.DataFrame(
                {
                    "disease": list(self.DISEASES.keys()),
                    "normalized_name": list(self.DISEASES.values()),
                }
            ).to_csv(normalized_csv_path, index=False)
        except OSError as e:
            raise OSError(f"Could not write {normalized_csv_path.name}: {e}") from e

        print(self.DISEASES)
        return

    def _disease_paths(self, disease_name: str) -> DiseasePaths:
        """Validates the disease name against DISEASES and returns its paths."""

        if self.DATASET_PATH is None:
            raise ValueError(f"Dataset not properly configured by worker! How did this happen?")
        elif disease_name not in self.DISEASES.keys():
            raise ValueError(
                f"Unknown disease {disease_name!r}. "
                f"Dataset '{self.DATASET_PATH.name}' has: {self.DISEASES}"
            )

        return DiseasePaths(self.DATASET_PATH, disease_name)

    # ==================================================================
    # PORCELAIN (operate on every disease folder of the mounted dataset)
    # ==================================================================
    @classmethod
    def mount(cls, dataset_name: str):
        """
        Validates the dataset name, normalizes the cases.csv files, and returns a new worker.
        Atomic: if anything fails, no file is renamed and no worker is created.
        """
        # --- resolve ---
        if (
                not isinstance(dataset_name, str)
                or not dataset_name
                or dataset_name in (".", "..")
                or "\\" in dataset_name
                or Path(dataset_name).name != dataset_name
        ):
            raise ValueError(
                f"Invalid dataset name {dataset_name!r}: Only a bare dataset name (no paths) is allowed."
            )

        path = cls.ROOT / dataset_name
        if not path.is_dir():
            raise FileNotFoundError(
                f"Dataset '{dataset_name}' not found. Looked in: {path}"
            )

        # --- create the worker and configure its parameters---
        worker = cls(dataset_name)
        try:
            worker._configure()
        except DatasetWorkerHelpers.NormalizationError as e:
            print(f"Mount failed for '{dataset_name}': {e}")
            return None
        except OSError as e:
            if not worker.DISEASES:  # failed before configuration finished: no usable worker
                print(f"Mount failed for '{dataset_name}': {e}")
                return None
            print(f"Warning: {e}. Worker is still available!")

        print(f"Worker mounted on: {worker.DATASET_PATH.name} ({len(worker.DISEASES)} diseases)")
        return worker

    def clean_dataset(self) -> None:
        def quick_delete(path : Path) -> None:
            try:
                os.unlink(path)
            except FileNotFoundError:
                return
            print(f"Deleted {path.name}")

        """Deletes junk files in every disease folder. Can be run safely at the start of each new session."""
        for disease in self.DISEASES.keys():
            paths = self._disease_paths(disease)

            # Never delete cases.csv
            DatasetWorkerHelpers.delete_trash(paths.disease_folder, paths.cases_csv)

        # Clean extra junk files
        quick_delete(self.DATASET_PATH / "master.csv")
        quick_delete(self.DATASET_PATH / "cases_train.csv")
        quick_delete(self.DATASET_PATH / "cases_test.csv")

    def generate_diagnosis_questions(self) -> None:
        """Generates queries.txt for every disease folder. This .txt can then be fed to LLMs for distillation."""
        for disease in self.DISEASES.keys():
            paths = self._disease_paths(disease)

            cases_df = DatasetWorkerHelpers.read_csv(paths.cases_csv)

            txt_path = paths.disease_folder / f"{paths.cases_csv.stem}.txt"

            DatasetWorkerHelpers.write_query(text_path=txt_path, cases_df=cases_df, disease=disease, block_function=DatasetWorkerHelpers.diagnosis_question_block)
            print(f"Successfully formatted {len(cases_df)} queries into {txt_path.name}")

    def attach_scores(self) -> None:
        """ONLY USABLE AFTER PROMPT 3 HAS BEEN USED AND result.json AVAILABLE

        Creates cases_evaluated.csv in every disease folder, by attaching the scores from result.json to cases.csv.
        """
        required_cols = ['case_id', 'case_presentation_score', 'integrative_reasoning_score', 'transparency_score', 'average_score']

        def preprocess_scores(scores_df : pd.DataFrame, metrics):
            # Check if all cols are present
            if not all(col in scores_df.columns for col in metrics):
                return None

            scores_df = scores_df.drop_duplicates(subset=['case_id'])

            # Convert sub-scores to numeric values
            for metric in metrics:
                scores_df[metric] = scores_df[metric].apply(pd.to_numeric, errors='coerce')

            return scores_df


        for disease in self.DISEASES.keys():
            paths = self._disease_paths(disease)

            # Read result.json and normalize scores
            try:
                json_df = DatasetWorkerHelpers.read_json(paths.result_json)
            except FileNotFoundError as e:
                print(f"Error: {e}")
                break

            scores_df = preprocess_scores(json_df, metrics=required_cols[1:])
            if scores_df is None:
                print(f"Broken {paths.result_json.stem} because some metrics are missing.")
                continue

            # Load original cases.csv
            cases_df = DatasetWorkerHelpers.read_csv(paths.cases_csv)

            if 'average_score' in cases_df.columns:
                cases_df = cases_df.drop(columns=['average_score'])

            # Merge scores into cases.csv
            merged_df = cases_df.merge(scores_df[required_cols], on='case_id', how='left')
            merged_df = merged_df.dropna()

            merged_df.to_csv(paths.disease_folder / f"{disease}_cases_evaluated.csv", index=False)

            print(f"Successfully attached scores into {paths.cases_csv.stem}. Eval stored in {disease}_cases_evaluated.csv")

        return None

    def display_metrics(self) -> pd.DataFrame:
        """ONLY USABLE AFTER PROMPT 3 HAS BEEN USED AND result.json AVAILABLE

        Displays metrics found in cases_evaluated.csv for every disease folder.
        """

        metrics = ['case_presentation_score', 'integrative_reasoning_score', 'transparency_score', 'average_score']

        def get_metrics(eval_df : pd.DataFrame, base_df: pd.DataFrame):
            if not all(col in eval_df.columns for col in metrics):
                return None

            return {
                "avg_presentation": eval_df['case_presentation_score'].mean(),
                "avg_reasoning": eval_df['integrative_reasoning_score'].mean(),
                "avg_transparency": eval_df['transparency_score'].mean(),
                "overall_avg": eval_df['average_score'].mean(),
                "total_cases": len(base_df),
                "rated_cases": len(eval_df)
            }

        def pretty_print_metrics(all_metrics : dict):
            # Convert dictionary to DataFrame
            df = pd.DataFrame.from_dict(all_metrics, orient='index')

            # Rename columns for clarity
            df = df.rename(columns={
                "overall_avg": "Overall (0-5)",
                "avg_presentation": "Presentation",
                "avg_reasoning": "Reasoning",
                "avg_transparency": "Transparency",
                "rated_cases": "Sampled",
                "total_cases": "Total"
            })

            # Add coverage ratio string (e.g., "10/12")
            df["Sample Ratio"] = df["Sampled"].astype(str) + "/" + df["Total"].astype(str)

            # Reorder and format columns
            cols = ["Overall (0-5)", "Presentation", "Reasoning", "Transparency", "Sample Ratio"]
            df = df[cols].round(2)

            return df


        all_diseases_metrics = {}

        for disease in self.DISEASES.keys():
            paths = self._disease_paths(disease)

            eval_df = DatasetWorkerHelpers.read_csv(paths.disease_folder / f"{disease}_cases_evaluated.csv")
            base_df = DatasetWorkerHelpers.read_csv(paths.cases_csv)

            if eval_df is None:
                print(f"Metrics for {disease} not available. Skipping...")
                continue

            # Get metrics of current disease
            single_disease_metrics = get_metrics(eval_df, base_df)

            if single_disease_metrics is None:
                print(f"Certain metrics missing for {disease}. Skipping...")
                continue

            # If all metrics present, append them to master dict
            all_diseases_metrics[disease] = single_disease_metrics

        return pretty_print_metrics(all_metrics=all_diseases_metrics)

    def build_master_dataset(self) -> None:
        """Combines every evaluated disease into one evaluated_cases.csv at the root of the dataset."""
        columns = ["case_id", "gender", "age", "case_text", "average_score"]
        frames = []

        for disease, normalized_name in self.DISEASES.items():
            if normalized_name is None or pd.isna(normalized_name):
                print(f"{disease}: no normalized name. Skipping...")
                continue

            paths = self._disease_paths(disease)

            evaluated_df = DatasetWorkerHelpers.read_csv(
                paths.disease_folder / f"{disease}_cases_evaluated.csv"
            )
            if evaluated_df is None:
                print(f"{disease}: cases have not been evaluated yet. Skipping...")
                continue

            frame = evaluated_df.loc[evaluated_df["average_score"] != 0, columns].copy()
            frame["disease"] = normalized_name
            frames.append(frame)

        if not frames:
            print("Nothing to build the master dataset from.")
            return

        combined_df = pd.concat(frames, ignore_index=True)
        output_csv = self.DATASET_PATH / "master.csv"
        combined_df.to_csv(output_csv, index=False)
        print(f"Built master dataset at {output_csv} with {len(combined_df)} cases.")

    def assign_splits(self, max_ratio: float = 2.5, settings_cap : int = 0) -> None:
        """
        Splits the master dataset (evaluated_cases.csv) into (train_df, test_df).
        """
        # Attempt to load master.csv
        master_df = DatasetWorkerHelpers.read_csv(self.DATASET_PATH / "master.csv")
        if master_df is None:
            print("Master dataset not available. Run previous steps in notebook first!")
            return None

        # Cases available per disease, and the cap derived from the smallest one (cap = 2.5 * min)
        counts = master_df.groupby('disease').size()
        cap = math.ceil(max_ratio * counts.min()) if settings_cap == 0 else settings_cap

        included_index, test_index = [], []

        for disease, group in master_df.groupby('disease'):
            if len(group) > cap:
                group = group.sort_values(['average_score', 'case_id'], ascending=[False, True]).head(cap)

            test_ids = DatasetWorkerHelpers.pick_test_cases(disease_df=group)

            included_index.extend(group.index)  # only the (possibly sampled) cases take part in the split
            test_index.extend(group.index[group['case_id'].isin(test_ids)])

        is_included = master_df.index.isin(included_index)
        is_test = master_df.index.isin(test_index)

        # Output to .csv files
        test_df = master_df[is_test]
        test_df.to_csv(self.DATASET_PATH / "cases_test.csv", index=False)

        train_df = master_df[is_included & ~is_test]
        train_df.to_csv(self.DATASET_PATH / "cases_train.csv", index=False)

        return train_df.reset_index(drop=True), test_df.reset_index(drop=True)

    def read_soap_notes(self):
        def template(file_type : str):
            return self.DATASET_PATH / f"cases_{file_type}_soap.jsonl"

        try:
            train_df = DatasetWorkerHelpers.read_jsonl(template("train"))
            test_df = DatasetWorkerHelpers.read_jsonl(template("test"))
        except FileNotFoundError as e:
            print(f"Error: {e}")
            return None, None

        return train_df, test_df

# ======================================================================
# PUBLIC (call this, to start worker)
# ======================================================================
_worker: DatasetWorker | None = None  # the current worker, kept only so it can be destroyed on the next call

def mount_worker(dataset_name: str) -> DatasetWorker:
    """Public entry point: destroys the previous worker, then builds a brand-new one."""
    global _worker

    if _worker is not None:
        _worker.close()  # invalidate it and release anything it holds
        _worker = None   # drop reference so it can be garbage collected

    _worker = DatasetWorker.mount(dataset_name)  # if this raises, _worker stays None
    return _worker