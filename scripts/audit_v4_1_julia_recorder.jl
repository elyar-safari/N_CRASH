# Run against the public Julia estimator and logger. JSON3 enables the optional recorder.
using JSON3
using Logging
using Pkg
using SHA
using SymbolicRegression
using TOML
using Random

const SR = SymbolicRegression

struct AuditLog <: AbstractLogger
    events::Vector{Dict{String,Any}}
end
Logging.min_enabled_level(::AuditLog) = Logging.Info
Logging.shouldlog(::AuditLog, level, mod, group, id) = level >= Logging.Info
Logging.catch_exceptions(::AuditLog) = false

function Logging.handle_message(logger::AuditLog, level, message, mod, group, id, file, line; kws...)
    if message == "search" && haskey(kws, :data)
        push!(logger.events, deepcopy(kws[:data]))
    end
    return nothing
end

function array_fixture()
    x = Float32.(collect(-64:67) ./ 32)
    y = 2.5f0 .* x .- 3f0
    noise = randn(MersenneTwister(89664), Float32, length(x))
    return x, y, noise
end

function run_fixture(folder, name, x, y, recorder)
    audit = AuditLog(Dict{String, Any}[])
    trace = joinpath(folder, name * "-record.json")
    rounds, populations = 5, 3
    Random.seed!(42)
    opts = Options(;
        binary_operators=[+, -, *, /], unary_operators=[abs, sin, cos, exp],
        populations, population_size=20, maxsize=14, maxdepth=5,
        deterministic=true, seed=42, parsimony=0.003,
        ncycles_per_iteration=20, use_recorder=recorder, recorder_file=trace,
        input_stream=devnull, output_directory=folder,
    )
    last, hall = equation_search(
        reshape(x, 1, :), y; options=opts, parallelism=:serial,
        niterations=rounds, return_state=true, run_id=name,
        logger=SR.SRLogger(audit; log_interval=1), progress=false, verbosity=0,
    )
    frontier = SR.calculate_pareto_frontier(hall)
    @assert !isempty(frontier) && !isempty(audit.events)
    result = Dict(
        "name" => name, "x" => x, "y" => y,
        "niterations" => rounds, "populations" => populations, "population_size" => 20,
        "ncycles_per_iteration" => 20, "parsimony" => 0.003, "recorded" => recorder,
        "frontier" => [Dict("equation" => SR.string_tree(item.tree, opts; pretty=false),
                            "complexity" => SR.compute_complexity(item, opts), "loss" => item.loss)
                       for item in frontier],
        "logger_events" => audit.events,
    )
    if recorder
        @assert isfile(trace)
        result["recorder_sha256"] = bytes2hex(sha256(read(trace)))
    end
    return result
end

function domain_probes()
    finite_x = Float32[-2, -0.125, 0.125, 2]
    x = Float32[-2, 0, 2, 100]
    out = Dict(
        "finite_x" => finite_x, "x" => x,
        "abs" => abs.(finite_x), "sin" => sin.(finite_x), "cos" => cos.(finite_x),
        "exp" => exp.(finite_x), "reciprocal_finite" => isfinite.(1f0 ./ x),
        "exp_finite" => isfinite.(exp.(x)),
    )
    return out
end

function main(folder)
    @assert Pkg.OFFLINE_MODE[]
    @assert VERSION == v"1.10.14"
    @assert pkgversion(SR) == v"1.11.3"
    recorder = Base.get_extension(SR, :SymbolicRegressionJSON3Ext) !== nothing
    @assert recorder
    x, y, noise = array_fixture()
    dependency = Pkg.dependencies()[Base.PkgId(SR).uuid]
    recorded = run_fixture(folder, "linear", x, y, true)
    random, recorder_failure = try
        run_fixture(folder, "independent_noise_recorder", x, noise, true), nothing
    catch failure
        failure isa KeyError || rethrow()
        expected_stack = any(frame -> occursin("SingleIteration.jl", string(frame.file)), stacktrace(catch_backtrace()))
        expected_stack || rethrow()
        problem = Dict("exception" => string(typeof(failure)), "detail" => sprint(showerror, failure),
                       "origin" => "SymbolicRegression SingleIteration.jl",
                       "recorder_result_written" => isfile(joinpath(folder, "independent_noise_recorder-record.json")))
        run_fixture(folder, "independent_noise", x, noise, false), problem
    end
    result = Dict(
        "julia" => string(VERSION), "symbolic_regression" => string(pkgversion(SR)),
        "symbolic_regression_tree" => string(dependency.tree_hash),
        "recorder_available" => recorder, "offline" => true,
        "fixture" => [recorded, random],
        "domain" => domain_probes(),
    )
    if recorder_failure !== nothing
        result["recorder_negative_control_failure"] = recorder_failure
    end
    if recorder
        result["json3"] = string(pkgversion(JSON3))
    end
    open(joinpath(folder, "native-julia.toml"), "w") do io
        TOML.print(io, result; sorted=true)
    end
end

main(ARGS[1])
