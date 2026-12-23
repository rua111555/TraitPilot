# The public BGLR data object stores markers and phenotypes in the same order.
args <- commandArgs(trailingOnly=TRUE)
stopifnot(length(args) == 1L)
root <- args[1]
load(file.path(root, "wheat.RData"))
stopifnot(identical(dim(wheat.X), c(599L,1279L)), nrow(wheat.Y)==599L,
          identical(rownames(wheat.A), rownames(wheat.Y)), all(wheat.X %in% c(0,1)))
ids <- data.frame(FID="W", IID=rownames(wheat.Y))
save.table <- function(x, name) write.table(x, file.path(root, name), sep="\t", quote=FALSE, row.names=FALSE)
save.table(cbind(ids, wheat.X), "wheat.tsv")
save.table(data.frame(ids, yield=wheat.Y[,1]), "yield.tsv")
