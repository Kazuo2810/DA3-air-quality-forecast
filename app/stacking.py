from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, RegressorMixin, clone
from sklearn.model_selection import TimeSeriesSplit
from sklearn.utils.validation import check_is_fitted


class TimeSeriesStackingRegressor(RegressorMixin, BaseEstimator):
    """Stacking regressor using expanding-window out-of-fold predictions.

    Early rows without out-of-fold predictions are excluded from fitting the
    meta-estimator. This avoids cross_val_predict's requirement that every
    sample appears in exactly one test fold.
    """

    def __init__(self, estimators, final_estimator=None, n_splits=2):
        self.estimators = estimators
        self.final_estimator = final_estimator
        self.n_splits = n_splits

    def fit(self, X, y):
        X = np.asarray(X)
        y = np.asarray(y)
        if len(X) <= self.n_splits + 1:
            raise ValueError(
                f"Need more than {self.n_splits + 1} rows for time-series stacking; "
                f"received {len(X)}."
            )

        splitter = TimeSeriesSplit(n_splits=self.n_splits)
        oof_predictions = []
        oof_targets = []
        splits = list(splitter.split(X))

        for fold_number, (train_indices, valid_indices) in enumerate(splits, start=1):
            print(
                f"Stacking fold {fold_number}/{len(splits)}: "
                f"fit={len(train_indices):,}, validate={len(valid_indices):,}",
                flush=True,
            )
            fold_predictions = []
            for name, estimator in self.estimators:
                print(f"  Fitting fold model: {name}", flush=True)
                fold_model = clone(estimator)
                fold_model.fit(X[train_indices], y[train_indices])
                fold_predictions.append(
                    np.asarray(fold_model.predict(X[valid_indices])).reshape(-1)
                )
            oof_targets.append(y[valid_indices])
            oof_predictions.append(np.column_stack(fold_predictions))

        meta_X = np.vstack(oof_predictions)
        meta_y = np.concatenate(oof_targets)

        self.estimators_ = []
        for name, estimator in self.estimators:
            print(f"Fitting final stacking base model: {name}", flush=True)
            fitted = clone(estimator)
            fitted.fit(X, y)
            self.estimators_.append((name, fitted))

        if self.final_estimator is None:
            from sklearn.linear_model import Ridge
            final_estimator = Ridge(alpha=1.0)
        else:
            final_estimator = clone(self.final_estimator)

        self.final_estimator_ = final_estimator.fit(meta_X, meta_y)
        self.n_features_in_ = X.shape[1]
        print("Time-series stacking fit complete.", flush=True)
        return self

    def predict(self, X):
        check_is_fitted(self, ["estimators_", "final_estimator_"])
        X = np.asarray(X)
        meta_X = np.column_stack(
            [estimator.predict(X) for _, estimator in self.estimators_]
        )
        return self.final_estimator_.predict(meta_X)
