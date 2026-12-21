args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 6L)
prefix <- args[[1]]
phenotype_path <- args[[2]]
design_path <- args[[3]]
methods <- strsplit(args[[4]], ",", fixed = TRUE)[[1]]
out <- normalizePath(args[[5]], mustWork = TRUE)
threads <- as.integer(args[[6]])
stopifnot(threads >= 1, length(methods) > 0, all(methods %in% c("GLM", "MLM", "FarmCPU")))

library(rMVP)
library(bigmemory)
read_input <- function(path) {
    read.delim(path, check.names = FALSE, colClasses = c(Taxa = "character"), quote = "")
}
phenotypes <- read_input(phenotype_path)
design <- read_input(design_path)
ids <- read.table(paste0(prefix, ".fam"), colClasses = "character", comment.char = "")[[2]]
stopifnot(!anyDuplicated(ids), identical(ids, phenotypes$Taxa), identical(ids, design$Taxa))
fixed <- NULL
if (ncol(design) > 1) {
    fixed <- as.matrix(design[, -1, drop = FALSE])
    stopifnot(is.numeric(fixed), all(is.finite(fixed)))
}
work <- tempfile(pattern = "mvp-", tmpdir = out)
stopifnot(dir.create(work))
setwd(work)
MVP.Data(fileBed = prefix, filePhe = phenotype_path, fileKin = TRUE,
         out = "mvp.fm", ncpus = threads)
observed <- read.table("mvp.fm.geno.ind", colClasses = "character", comment.char = "")[[1]]
stopifnot(identical(ids, observed))
geno <- attach.big.matrix("mvp.fm.geno.desc")
kinship <- attach.big.matrix("mvp.fm.kin.desc")
markers <- read.delim("mvp.fm.geno.map", check.names = FALSE)
stopifnot(nrow(geno) == length(ids), nrow(markers) == ncol(geno), nrow(kinship) == length(ids))
for (trait in names(phenotypes)[-1]) {
    MVP(phe = phenotypes[, c("Taxa", trait), drop = FALSE], geno = geno, map = markers,
        K = kinship, CV.GLM = fixed, CV.MLM = fixed, CV.FarmCPU = fixed,
        method = methods, ncpus = threads, vc.method = "BRENT", method.bin = "static",
        threshold = 0.05 / ncol(geno), file.output = c("pmap", "log"), outpath = out)
}
