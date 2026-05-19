import React, { useState } from 'react';

function AnimatedPoll() {
  const [options, setOptions] = useState([
    { id: 1, label: 'Option A', votes: 0 },
    { id: 2, label: 'Option B', votes: 0 },
    { id: 3, label: 'Option C', votes: 0 },
  ]);

  const [selectedOption, setSelectedOption] = useState(null);

  const handleVote = () => {
    if (selectedOption === null) return; // do nothing if no option is selected
    setOptions((prev) =>
      prev.map((option) => {
        if (option.id === selectedOption) {
          return { ...option, votes: option.votes + 1 };
        }
        return option;
      })
    );
    // reset selection
    setSelectedOption(null);
  };

  const totalVotes = options.reduce((sum, option) => sum + option.votes, 0);

  return (
    <div className="p-4 max-w-md mx-auto">
      <h1 className="text-xl font-bold mb-4">Animated Quick Poll</h1>
      <div className="space-y-2 mb-4">
        {options.map((option) => (
          <label key={option.id} className="flex items-center space-x-2">
            <input
              type="radio"
              name="poll"
              value={option.id}
              checked={selectedOption === option.id}
              onChange={() => setSelectedOption(option.id)}
            />
            <span>{option.label}</span>
          </label>
        ))}
      </div>

      <button
        className="px-4 py-2 bg-blue-600 text-white rounded hover:bg-blue-500"
        onClick={handleVote}
      >
        Vote
      </button>

      <h2 className="text-lg font-semibold mt-6 mb-2">Results</h2>
      <div className="space-y-4">
        {options.map((option) => {
          const percentage = totalVotes > 0 ? (option.votes / totalVotes) * 100 : 0;
          return (
            <div key={option.id}>
              <div className="text-sm mb-1 flex justify-between">
                <span>{option.label}</span>
                <span>{option.votes} votes</span>
              </div>
              <div className="w-full bg-slate-200 h-4 rounded">
                <div
                  className="bg-blue-500 h-4 rounded transition-all duration-500"
                  style={{ width: `${percentage}%` }}
                ></div>
              </div>
            </div>
          );
        })}
      </div>
      <p className="mt-2 text-sm">Total Votes: {totalVotes}</p>
    </div>
  );
}

export default AnimatedPoll;