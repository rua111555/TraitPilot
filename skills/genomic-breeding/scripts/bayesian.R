# Input files are produced from the same training-fold transformations as GBLUP.
suppressPackageStartupMessages(library(BGLR))
args <- commandArgs(trailingOnly=TRUE)
stopifnot(length(args) == 6L)
base <- args[1]
n <- as.integer(args[2])
m <- as.integer(args[3])
iterations <- as.integer(args[4])
burn <- as.integer(args[5])
set.seed(as.integer(args[6]))
stopifnot(n > 0, m > 0, burn >= 0, iterations > burn + 10)
X <- matrix(readBin(file.path(base,"markers.bin"), "double", n*m, endian="little"), nrow=n, byrow=TRUE)
y <- readBin(file.path(base,"y.bin"), "double", n, endian="little")
stopifnot(length(y)==n, all(is.finite(X)), any(is.na(y)))
models <- c("BayesA", "BayesB", "BayesC", "BRR", "BL")
pred <- sapply(models, function(model) {
  set.seed(as.integer(args[6]) + 1000L * match(model, models))
  fit <- withCallingHandlers(
    BGLR(y=y, ETA=list(list(X=X,model=model)), nIter=iterations, burnIn=burn,
         verbose=FALSE, saveAt=file.path(base,paste0(model,"_"))),
    warning=function(w) stop(model, " failed validation: ", conditionMessage(w)))
  fit$yHat[is.na(y)]
}, simplify=FALSE)
write.table(as.data.frame(pred), file.path(base, "pred.tsv"), quote=FALSE, sep="\t", row.names=FALSE)
